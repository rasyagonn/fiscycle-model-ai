"""Causal per-parameter anomaly evidence and episode grouping."""
import hashlib

import numpy as np
import pandas as pd

from .anomaly import fit_anomaly, score_anomaly
from .data import PARAMETERS


def fit_events(train, selection, old_policy, config):
    settings = config['anomaly_events']
    review = {**old_policy['engineering_review'], 'anomaly_review_fraction':settings['if_review_fraction']}
    bundle = fit_anomaly(train, selection, {**old_policy,'engineering_review':review})
    for p in PARAMETERS:
        steps = train[f'{p}_diff'].abs()
        positive = steps[steps.gt(1e-9)]
        bundle.setdefault('floors', {})[p] = max(float(positive.quantile(.1)) if len(positive) else 0, 1e-4)
        runs = train[f'{p}_flat_minutes']
        bundle.setdefault('flat_minutes', {})[p] = max(settings['flatline_min_minutes'], float(runs.quantile(settings['flatline_quantile'])))
    return bundle


def detect(clean, old_features, enhanced, bundle, old_policy, config):
    flags, forests = score_anomaly(clean, old_features, bundle, old_policy)
    settings = config['anomaly_events']
    data = {}
    for p in PARAMETERS:
        quality = flags[p]
        floor = bundle['floors'][p] if bundle else np.inf
        mad = (1.4826*enhanced[f'{p}_mad']).clip(lower=floor)
        z = enhanced[f'{p}_robust_delta']/mad
        change = enhanced[f'{p}_diff']
        extreme = change.abs().ge(3*floor)
        peer_changes = pd.concat([enhanced[f'{q}_range30'].gt(3*bundle['floors'][q])
                                  for q in PARAMETERS if q!=p],axis=1).any(axis=1) if bundle else pd.Series(False,index=clean.index)
        data[p] = {
            'invalid_measurement': quality['invalid'],
            'missing_measurement': quality['missing'],
            'suspected_flatline': enhanced[f'{p}_flat_minutes'].ge(bundle['flat_minutes'][p] if bundle else np.inf) & peer_changes,
            'sudden_increase': quality['sudden_increase'] & extreme,
            'sudden_decrease': quality['sudden_decrease'] & extreme,
            'unusual_temporal': z.abs().gt(settings['robust_z_limit']) & extreme,
        }
        if 'operational_violation' in quality:
            data[p]['operational_violation'] = quality['operational_violation']
    # Isolated deviations remain inspectable as evidence. Only agreement enters the alert channel.
    both = pd.Series(True,index=clean.index)
    for view in ('point','context'):
        both &= forests[view]['flagged'] if view in forests else False
    data['multivariate'] = {'unusual_multivariate':both}
    return data, forests


def episodes(index, segment, flags, pool, settings):
    """Group confirmed flags; include clear-row hysteresis without using future rows."""
    completed = []
    confirmed = set()
    for parameter, categories in flags.items():
        for category, signal in categories.items():
            critical = category == 'operational_violation'
            count_needed = 1 if critical else settings['confirm_readings']
            on = None
            first = None
            streak = clear = 0
            last_alert = None
            event = None
            for i,(t, active) in enumerate(zip(index,signal.to_numpy(),strict=True)):
                if i and segment.iloc[i] != segment.iloc[i-1]:
                    if event:
                        completed.append({**event,'end_utc':index[i-1].isoformat(),'state':'interrupted'})
                    first, event, streak, clear, on = None, None, 0, 0, None
                if active:
                    clear = 0
                    if first is None:
                        first = t
                    streak += 1
                    if not event and streak >= count_needed:
                        eligible = critical or last_alert is None or t-last_alert >= pd.Timedelta(minutes=settings['cooldown_minutes'])
                        if eligible:
                            last_alert = t
                        on = t
                        identifier = hashlib.sha256(f'{pool}|{parameter}|{category}|{first.isoformat()}'.encode()).hexdigest()[:20]
                        event = {'event_id':identifier,'parameter':parameter,'reason':category,'start_utc':first.isoformat(),
                                 'confirmed_utc':t.isoformat(),'notify':bool(eligible),'severity':'high' if critical else 'review'}
                    if event:
                        confirmed.add(i)
                        if not critical and t-on >= pd.Timedelta(minutes=settings['escalate_minutes']):
                            event['severity'] = 'elevated_review'
                else:
                    if event:
                        clear += 1
                        if clear >= settings['recover_readings']:
                            completed.append({**event,'end_utc':t.isoformat(),'state':'recovered'})
                            event, first, streak, clear, on = None, None, 0, 0, None
                    else:
                        first, streak = None, 0
            if event:
                completed.append({**event,'end_utc':None,'state':'active'})
    return completed, confirmed


def evidence(clean, data, settings, pond):
    grouped, confirmed = episodes(clean.index,clean.segment,data,pond,settings)
    mask = np.logical_or.reduce([v.to_numpy() for f in data.values() for v in f.values()])
    days = clean.index.tz_convert('Asia/Jakarta').normalize().nunique()
    union = []
    for event in sorted(grouped,key=lambda e:e['start_utc']):
        start = pd.Timestamp(event['start_utc'])
        end = pd.Timestamp(event['end_utc']) if event['end_utc'] else clean.index[-1]
        if union and start <= union[-1][1]:
            union[-1][1] = max(union[-1][1],end)
        else:
            union.append([start,end])
    intervals = [(e-s).total_seconds()/60 for s,e in union]
    return {'rows':len(clean), 'calendar_days_wib':days, 'flag_rows':int(mask.sum()),
            'flags_per_day':float(mask.sum()/days), 'confirmed_flag_rows':len(confirmed),
            'category_episodes':len(grouped), 'merged_temporal_episodes':len(union),
            'episodes_per_day':len(union)/days, 'alerts_per_day':sum(e['notify'] for e in grouped)/days,
            'median_merged_duration_minutes':float(np.median(intervals)) if intervals else None,
            'categories':{p:{k:int(v.sum()) for k,v in vals.items()} for p,vals in data.items()},
            'ground_truth':'NOT_AVAILABLE', 'historical_cases':grouped[:12]}
