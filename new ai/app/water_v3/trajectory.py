"""Direct forecasts on the three-minute grid and a separately versioned artifact."""
import json
import logging
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from app.water_v2.data import HORIZONS, PARAMETERS, engineer, outside
from .model import UNITS, sha

GRID = tuple(range(3, 121, 3))
DEFAULT_ARTIFACT = Path(__file__).resolve().parents[2] / 'artifacts' / 'trajectory-v1'
VERSION = 'water-trajectory-1.0.0'
METHODS = {'persistence', 'historical_median', 'lead_time_hgb', 'multioutput_ridge'}
LOG = logging.getLogger(__name__)
SERVING_GUARD = {'turbidity': 'PRIOR_BENCHMARK_DEGRADATION'}


def feature_names(parameter):
    own = ('', '_lag5', '_lag15', '_lag30', '_lag60', '_mean15', '_median30',
           '_std30', '_min30', '_max30', '_rate', '_trend60', '_age_minutes')
    others = [f'{p}{s}' for p in PARAMETERS if p != parameter for s in ('', '_trend60', '_std30')]
    return ['hour_sin', 'hour_cos', 'delta_seconds', *(parameter+s for s in own), *others]


def load_trajectory(folder=None):
    root = Path(folder or DEFAULT_ARTIFACT)
    manifest = json.loads((root / 'freeze.json').read_text(encoding='utf-8'))
    file = root / 'bundle.joblib'
    if manifest['version'] != VERSION or sha(file) != manifest['sha256_bundle']:
        raise ValueError('Trajectory artifact digest or version mismatch')
    bundle = joblib.load(file)
    if bundle['version'] != VERSION or set(bundle['parameters']) != set(PARAMETERS):
        raise ValueError('Trajectory artifact contract mismatch')
    for parameter, spec in bundle['parameters'].items():
        if (set(spec['selected']) != set(GRID) or set(spec['selected'].values()) - METHODS
                or spec['features'] != feature_names(parameter)
                or any(spec['estimators'].get(method) is None
                       for method in set(spec['selected'].values()) & {'lead_time_hgb', 'multioutput_ridge'})):
            raise ValueError('Trajectory estimator contract mismatch')
    return bundle, manifest


def hgb_inputs(features, leads):
    return np.column_stack((features, leads / 120.0))


def valid_predictions(values, current, parameter, policy):
    values = np.asarray(values, dtype=float)
    valid = np.isfinite(values) & ~outside(pd.Series(values), policy['validity'][parameter]).to_numpy()
    return np.where(valid, values, current), valid


def _learned(row, spec, parameter, current):
    selected = set(spec['selected'].values())
    estimators = spec['estimators']
    x = row[spec['features']].to_numpy(dtype=float)[None, :]
    results = {}
    for method in selected & {'lead_time_hgb', 'multioutput_ridge'}:
        try:
            estimator = estimators[method]
            if method == 'lead_time_hgb':
                x_grid = hgb_inputs(np.repeat(x, len(GRID), axis=0), np.asarray(GRID))
                values = estimator.predict(x_grid)
            else:
                values = estimator.predict(x)[0]
            results[method] = dict(zip(GRID, current+values, strict=True))
        except (ArithmeticError, KeyError, RuntimeError, ValueError):
            LOG.warning('Trajectory component unavailable for %s/%s', parameter, method)
    return results


def forecasts(clean, parameter_quality, stale, issued, pool, policy, anchors, artifact):
    features = engineer(clean, policy).iloc[-1]
    origin = clean.index[-1]
    anchor_map = {(r['parameter'], r['horizon_minutes']): r for r in anchors}
    result = {}
    for p in PARAMETERS:
        current = float(features[p]) if pd.notna(features[p]) else None
        reason = ('STALE' if stale else 'INVALID_OR_MISSING_MEASUREMENT' if current is None else
                  'SHORT_HISTORY' if not features['warm'] else 'TRAJECTORY_ARTIFACT_UNAVAILABLE' if artifact is None else
                  'UNSEEN_POND' if pool != artifact['pond_id'] else
                  'ORIGIN_PRECEDES_TRAJECTORY_FIT' if origin <= pd.Timestamp(artifact['latest_fit_at']) else None)
        if reason is None:
            reason=SERVING_GUARD.get(p)
        spec = artifact['parameters'][p] if reason is None else None
        learned = _learned(features, spec, p, current) if spec else {}
        points = []
        for h in GRID:
            target = origin + pd.Timedelta(minutes=h)
            legacy = anchor_map.get((p, h))
            unavailable = target <= issued or current is None or stale
            method, why, value, kind, version = None, reason, None, 'unavailable', None
            if unavailable:
                why = 'STALE' if stale else 'INVALID_OR_MISSING_MEASUREMENT' if current is None else 'TARGET_ALREADY_PASSED'
            elif legacy and legacy['predicted_value'] is not None:
                method, why, value, kind, version = (legacy[k] for k in
                    ('method', 'reason_code', 'predicted_value', 'forecast_kind', 'model_version'))
            else:
                method = spec['selected'][h] if spec else 'persistence'
                version = artifact['version'] if artifact else VERSION
                raw = (current if method == 'persistence' else features[f'{p}_median30'] if method == 'historical_median'
                       else learned.get(method, {}).get(h, np.nan))
                result_value, valid = valid_predictions([raw], current, p, policy)
                value = float(result_value[0])
                if not valid[0]:
                    method, why = 'persistence', 'TRAJECTORY_MODEL_OUTPUT_UNAVAILABLE'
                kind = ('fallback' if why else 'selected_statistical' if method in ('persistence', 'historical_median')
                        else 'trained_ml')
            points.append({
                'parameter': p, 'horizon_minutes': h, 'target_at_utc': target.isoformat(),
                'target_at_wib': target.tz_convert('Asia/Jakarta').isoformat(),
                'predicted_value': value, 'expected_change': value-current if value is not None else None,
                'method': method, 'model_version': version, 'forecast_kind': kind, 'reason_code': why,
                'status': 'available' if value is not None else 'unavailable', 'interval': None,
            })
        result[p] = {'parameter': p, 'unit': UNITS[p], 'current_value': current,
                     'data_quality': 'STALE' if stale else parameter_quality[p], 'points': points}
    return result
