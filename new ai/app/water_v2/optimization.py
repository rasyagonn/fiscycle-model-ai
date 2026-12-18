"""Water V2.1 features and prediction methods shared by experiments and API."""
from pathlib import Path
import json

import numpy as np
import pandas as pd

from .data import PARAMETERS

POLICY = Path(__file__).with_name('policy_v21.json')
VERSION = 'water-v2.1.0-experimental'


def policy():
    return json.loads(POLICY.read_text(encoding='utf-8'))


def enrich(clean, base, previous_policy):
    blocks = []
    for _, group in clean.groupby('segment', sort=False):
        t = group.index
        part = base.loc[t]
        x = {'regime_late': (t >= pd.Timestamp(previous_policy['regime_split_utc'])).astype(float)}
        day = t.get_indexer(t-pd.Timedelta(hours=24), method='pad', tolerance=pd.Timedelta(minutes=6))
        for p in PARAMETERS:
            v = group[p]
            for w in (5, 180, 360, 1440):
                x[f'{p}_med{w}'] = v.rolling(f'{w}min', min_periods=3).median()
            tm = t.to_series().diff().dt.total_seconds()/60
            lag = t.get_indexer(t-pd.Timedelta(minutes=30), method='pad', tolerance=pd.Timedelta(minutes=3))
            elapsed = (t-t[np.maximum(lag,0)]).total_seconds()/60
            x[f'{p}_slope30'] = (v-np.where(lag>=0,v.to_numpy()[lag],np.nan))/np.where(elapsed>0,elapsed,np.nan)
            x[f'{p}_acceleration'] = part[f'{p}_rate'].diff()/tm
            x[f'{p}_ewma'] = v.ewm(halflife='20min', times=t, min_periods=3, ignore_na=True).mean()
            ref = v.shift().rolling('30min', min_periods=6).median()
            deviation = (v-ref).abs()
            x[f'{p}_robust_delta'] = v-ref
            x[f'{p}_mad'] = deviation.shift().rolling('60min', min_periods=12).median()
            x[f'{p}_same_hour'] = np.where(day>=0,v.to_numpy()[day],np.nan)
        blocks.append(pd.DataFrame(x,index=t))
    return base.join(pd.concat(blocks))


def columns_for(features, parameter, tds='history', regime=False):
    suffixes = ('', '_diff', '_slope30', '_lag15', '_lag60', '_trend60', '_std30', '_med180', '_ewma', '_age_minutes')
    result = ['hour_sin','hour_cos']
    for p in PARAMETERS:
        if p == 'tds' and parameter != 'tds':
            if tds == 'none':
                continue
            if tds == 'current':
                result.append(p)
                continue
            if tds == 'lags':
                result.extend([p, 'tds_lag15','tds_lag60','tds_med180'])
                continue
        result.extend(p+s for s in suffixes)
    result.extend(f'{parameter}{s}' for s in ('_med5','_med360','_med1440','_same_hour','_acceleration','_mad'))
    if tds == 'interaction':
        result.extend(('cross_ph_tds','cross_turbidity_tds'))
    if regime:
        result.extend(('regime_late','diag_ph_noise_mv'))
    return [c for c in result if c in features]


def values(spec, x):
    p,h = spec['parameter'],spec['horizon']
    current = x[p].to_numpy()
    kind = spec['kind']
    if kind == 'median':
        y = x[f'{p}_median30'].to_numpy()
    elif kind == 'ewma':
        y = x[f'{p}_ewma'].to_numpy()
    elif kind == 'seasonal':
        y = .5*(current+x[f'{p}_same_hour'].to_numpy())
    elif kind == 'drift':
        bound = x[f'{p}_range60'].fillna(0).to_numpy()
        y = current+np.clip(x[f'{p}_slope30'].fillna(0).to_numpy()*h*.5,-bound,bound)
    elif spec['model'] is not None:
        fitted = spec['model'].predict(x[spec['features']])
        return current+spec['shrink']*(fitted if spec['residual'] else fitted-current)
    else:
        y = current
    return np.where(np.isfinite(y),y,current)


def interval_width(spec, x):
    band = spec.get('band')
    if not band:
        return np.full(len(x), np.nan)
    radius = band['radius']
    if band['method'] == 'fixed':
        return np.full(len(x), radius)
    volatility = x[f"{spec['parameter']}_std30"].fillna(0).to_numpy()
    return radius*np.clip(1+volatility/band['floor'],1,3)
