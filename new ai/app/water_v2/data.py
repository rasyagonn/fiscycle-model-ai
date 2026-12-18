"""Shared causal QA, time features, and isolated future label construction."""
from pathlib import Path
import json

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

PARAMETERS = ('ph', 'temperature', 'turbidity', 'tds')
HORIZONS = (30, 60, 120)
LAGS = (5, 10, 15, 30, 60, 120)
WINDOWS = (15, 30, 60)
DIAGNOSTICS = ('ph_noise_mv', 'ph_mv', 'ph_mv_min', 'ph_mv_max', 'rssi', 'turb_mv', 'uptime_s', 'psu_status')
POLICY_PATH = Path(__file__).with_name('policy.json')


class Limits(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    minimum: float | None = None
    maximum: float | None = None
    sentinels: list[float] = Field(default_factory=list)

    @model_validator(mode='after')
    def ordered(self):
        if self.minimum is not None and self.maximum is not None and self.minimum >= self.maximum:
            raise ValueError('minimum must be below maximum')
        return self


class OperationalLimits(Limits):
    approved_source: str = Field(min_length=1)
    approved_by: str = Field(min_length=1)

    @model_validator(mode='after')
    def provenance(self):
        if (not self.approved_source.strip() or not self.approved_by.strip() or self.sentinels
                or (self.minimum is None and self.maximum is None)):
            raise ValueError('operational limits require actual limits and approval provenance')
        return self


def read_policy(path=POLICY_PATH):
    policy = json.loads(Path(path).read_text(encoding='utf-8'))
    if set(policy['validity']) != set(PARAMETERS) or set(policy['operational_thresholds']) - set(PARAMETERS):
        raise ValueError('Unknown or missing parameter policy')
    for limits in policy['validity'].values():
        Limits.model_validate(limits)
    for limits in policy['operational_thresholds'].values():
        OperationalLimits.model_validate(limits)
    for key in ('gap_seconds', 'stale_seconds', 'target_tolerance_seconds', 'lag_tolerance_seconds', 'minimum_history_minutes', 'confirm_readings'):
        if not isinstance(policy[key], int) or policy[key] <= 0:
            raise ValueError(f'Positive integer required: {key}')
    return policy


def outside(values, limits):
    result = values.isin(limits.get('sentinels', []))
    if limits.get('minimum') is not None:
        result |= values.lt(limits['minimum'])
    if limits.get('maximum') is not None:
        result |= values.gt(limits['maximum'])
    return result


def prepare(frame, policy):
    """One pond per invocation. Invalid measurements become NaN and retain a reason."""
    source = frame.copy()
    if source.empty:
        raise ValueError('History is empty')
    if source.pool_id.isna().any() or source.pool_id.nunique() != 1:
        raise ValueError('History must contain one identified pond')
    timestamp = pd.to_datetime(source['created_at'], utc=True, format='mixed', errors='raise')
    if timestamp.isna().any() or timestamp.duplicated().any():
        raise ValueError('Missing or duplicate measurement timestamps')
    source.index = pd.DatetimeIndex(timestamp, name='timestamp')
    source = source.sort_index()
    delta = source.index.to_series().diff().dt.total_seconds()
    out = pd.DataFrame({'delta_seconds': delta, 'segment': delta.gt(policy['gap_seconds']).cumsum()}, index=source.index)
    for name in PARAMETERS:
        raw = source[name]
        numeric = pd.to_numeric(raw, errors='coerce').astype(float)
        invalid = outside(numeric, policy['validity'][name]) | (raw.notna() & ~np.isfinite(numeric))
        out[name] = numeric.mask(invalid)
        out[f'{name}_qa'] = np.select([invalid, numeric.isna()], ['INVALID', 'MISSING'], default='VALID')
    for name in DIAGNOSTICS:
        values = source.get(name, pd.Series(np.nan, index=out.index))
        if name == 'psu_status':
            values = values.astype('string').str.lower().map({'true': 1, 'false': 0, '1': 1, '0': 0})
        values = pd.to_numeric(values, errors='coerce').astype(float)
        out[f'diag_{name}'] = values.where(np.isfinite(values))
    return out


def engineer(clean, policy):
    """Rolling and approximate lags are trailing and cannot cross segment boundaries."""
    parts = []
    for _, group in clean.groupby('segment', sort=False):
        ts = group.index
        hour = ts.tz_convert('Asia/Jakarta').hour + ts.tz_convert('Asia/Jakarta').minute / 60
        elapsed = (ts - ts[0]).total_seconds() / 60
        cols = {'hour_sin': np.sin(2 * np.pi * hour / 24), 'hour_cos': np.cos(2 * np.pi * hour / 24),
                'delta_seconds': group.delta_seconds.where(group.delta_seconds.le(policy['gap_seconds'])),
                'warm': elapsed >= policy['minimum_history_minutes']}
        for p in PARAMETERS:
            v = group[p]
            cols[p] = v
            cols[f'{p}_missing'] = v.isna().astype(float)
            cols[f'{p}_age_minutes'] = (ts.to_series() - ts.to_series().where(v.notna()).ffill()).dt.total_seconds() / 60
            cols[f'{p}_diff'] = v.diff()
            cols[f'{p}_rate'] = v.diff() / group.delta_seconds * 60
            # Clip no measurements. Match only times at or before the requested lag.
            for lag in LAGS:
                requested = ts - pd.Timedelta(minutes=lag)
                idx = ts.get_indexer(requested, method='pad', tolerance=pd.Timedelta(seconds=policy['lag_tolerance_seconds']))
                cols[f'{p}_lag{lag}'] = np.where(idx >= 0, v.to_numpy()[idx], np.nan)
            for window in WINDOWS:
                roll = v.rolling(f'{window}min', min_periods=3)
                for stat in ('mean', 'median', 'std', 'min', 'max'):
                    cols[f'{p}_{stat}{window}'] = getattr(roll, stat)()
                cols[f'{p}_range{window}'] = cols[f'{p}_max{window}'] - cols[f'{p}_min{window}']
            cols[f'{p}_trend60'] = (v - cols[f'{p}_lag60']) / 60
            same_run = (v.ne(v.shift()) | v.isna()).cumsum()
            cols[f'{p}_flat_minutes'] = (ts.to_series() - ts.to_series().groupby(same_run).transform('first')).dt.total_seconds() / 60
        cols['cross_ph_tds'] = group.ph * group.tds
        cols['cross_turbidity_tds'] = group.turbidity * group.tds
        cols.update({f'diag_{p}': group[f'diag_{p}'] for p in DIAGNOSTICS})
        parts.append(pd.DataFrame(cols, index=ts))
    return pd.concat(parts)


def feature_columns(features, variant='base'):
    return [c for c in features if c != 'warm'
            and (variant == 'diagnostics' or not c.startswith('diag_'))
            and (variant != 'no_tds' or 'tds' not in c)]


def forecast_pairs(clean, features, p, h, policy):
    """Call per split. Reject invalid intervening readings and incomplete window edges."""
    ts = clean.index
    desired = ts + pd.Timedelta(minutes=h)
    tolerance = pd.Timedelta(seconds=policy['target_tolerance_seconds'])
    # Pandas nearest resolves tie toward later time. Never search for a nicer value.
    target = ts.get_indexer(desired, method='nearest', tolerance=tolerance)
    safe = np.maximum(target, 0)
    missing = clean[p].isna().to_numpy().cumsum()
    segment = clean.segment.to_numpy()
    good = ((target >= 0) & (segment == segment[safe]) & (missing == missing[safe])
            & clean[p].notna().to_numpy() & features.warm.to_numpy() & (desired + tolerance <= ts[-1]))
    origins = np.flatnonzero(good)
    return pd.DataFrame({'target_at': ts[safe[origins]], 'ideal_target_at': desired[origins],
                         'actual': clean[p].to_numpy()[safe[origins]], 'persistence': clean[p].to_numpy()[origins]},
                        index=ts[origins])
