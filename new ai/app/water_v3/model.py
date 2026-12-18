"""V3 model bundle and shared chronological inference."""
import copy
import hashlib
import json
import logging
import math
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from app.water_v2 import events_v21, optimization
from app.water_v2.data import PARAMETERS, HORIZONS, engineer, outside, prepare
from .risk import risk_scores, target

UNITS = {'ph':'pH','temperature':'°C','turbidity':'NTU','tds':'ppm'}
VERSION = 'water-v3.0.0-shadow'
log = logging.getLogger(__name__)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(folder):
    root = Path(folder)
    frozen = json.loads((root/'freeze.json').read_text(encoding='utf-8'))
    path = root/'bundle.joblib'
    if sha(path) != frozen['sha256_bundle']:
        raise ValueError('artifact digest mismatch')
    bundle = joblib.load(path)
    if bundle['version'] != frozen['version'] or not set(bundle['forecasts']) == {f'{p}:{h}' for p in PARAMETERS for h in HORIZONS}:
        raise ValueError('artifact contract mismatch')
    if not bundle['version'].startswith('water-v3.') and bundle['version'] != optimization.VERSION:
        raise ValueError('unsupported artifact version')
    return bundle,frozen


def full_features(clean,bundle):
    base = engineer(clean,bundle['policy'])
    return base,optimization.enrich(clean,base,bundle['policy'])


def inference(rows, pool, origin, issued, mode, bundle, shadow_allowed):
    ordered = sorted(rows,key=lambda r:pd.Timestamp(r['created_at']))
    if not ordered or pd.Timestamp(ordered[-1]['created_at']) > origin:
        raise ValueError('history must be non-empty and observable at origin')
    policy = bundle['policy']
    cfg = bundle['optimized_policy']
    frame = prepare(pd.DataFrame([{**r,'pool_id':pool} for r in ordered]),policy)
    latest = frame.index[-1]
    segment = frame.loc[frame.segment.eq(frame.segment.iloc[-1])]
    base,x = full_features(segment,bundle)
    quality = {p:segment[f'{p}_qa'].iloc[-1] for p in PARAMETERS}
    stale = (issued-latest).total_seconds()>policy['stale_seconds']
    # Replay uses its observation clock. Live uses the actual issue clock.
    model_reason = ('STALE' if stale else 'UNSEEN_POND' if pool!=bundle['pond_id'] else
                    'ORIGIN_PRECEDES_FROZEN_MODEL' if latest<=pd.Timestamp(bundle['latest_fit_at']) else None)
    overall = 'STALE' if stale else 'INVALID' if 'INVALID' in quality.values() else 'PARTIAL' if 'MISSING' in quality.values() else 'VALID'
    row = x.tail(1)
    ts = lambda t:t.tz_convert('Asia/Jakarta').isoformat()
    result = {'pool_id':pool,'version':bundle['version'],'mode':mode,'observed_at':latest.isoformat(),
              'latest_observation_utc':latest.isoformat(),'inference_at':issued.isoformat(),
              'prediction_at_utc':issued.isoformat(),'prediction_at_wib':ts(issued),
              'data_quality':overall,'parameter_quality':quality,'units':UNITS,
              'history_available':len(segment),'feature_schema_version':'water-causal-v2.1',
              'warnings':[model_reason] if model_reason else [],
              'provenance':'HISTORICAL_STREAM_REPLAY' if mode=='historical_replay' else 'RECEIVED_SENSOR_HISTORY',
              'model_versions':{key:bundle['version'] for key in ('anomaly','forecast','risk')}}

    # Compute observation flags using only the final point. The database owns the episode state.
    signals,forests = events_v21.detect(segment.tail(1),base.tail(1),row,
                                      bundle['anomaly'] if not model_reason else None,policy,cfg)
    flags = {p:[k for k,v in rs.items() if v.iloc[-1]] for p,rs in signals.items()}
    scores = {k:float(v['scores'][-1]) for k,v in forests.items() if np.isfinite(v['scores'][-1])}
    result['anomaly'] = {'status':'STALE' if stale else 'REVIEW' if any(flags.values()) else 'NO_FLAG',
                         'reason_codes':flags,'scores':scores,'score':scores.get('context',scores.get('point')),
                         'method':'rules_contextual_isolation_forest' if scores else 'rule_based',
                         'readiness':'experimental' if scores else 'baseline_only','active_events':[],
                         'operational_status':{p:None for p in PARAMETERS}}

    result['forecast'] = []
    for p in PARAMETERS:
        current = float(row[p].iloc[-1]) if row[p].notna().iloc[-1] else None
        for h in HORIZONS:
            spec = bundle['forecasts'][f'{p}:{h}']
            method = spec['algorithm']
            kind = spec['kind']
            fallback = None
            why = model_reason or ('INVALID_CURRENT_VALUE' if current is None else None)
            prediction, band = None,None
            if not why:
                if not row.warm.iloc[-1] and kind!='persistence':
                    prediction,method,fallback = current,'persistence','SHORT_HISTORY'
                else:
                    try:
                        prediction = float(optimization.values(spec,row)[0])
                        if not math.isfinite(prediction):
                            raise ValueError('non-finite forecast')
                    except (ValueError,RuntimeError,KeyError):
                        log.exception('Forecast failure for %s/%d',p,h)
                        prediction,method,fallback = current,'persistence','MODEL_ERROR'
                    if spec.get('band') and not fallback:
                        radius = float(optimization.interval_width(spec,row)[0])
                        if math.isfinite(radius) and radius>=0:
                            band = {'lower':prediction-radius,'upper':prediction+radius,'nominal_coverage':policy['interval_coverage'],
                                    'method':spec['band']['method'],'readiness':'experimental'}
            at = latest+pd.Timedelta(minutes=h)
            if at<=issued:
                prediction,band,why = None,None,'TARGET_ALREADY_PASSED'
            result['forecast'].append({'parameter':p,'unit':UNITS[p],'horizon_minutes':h,'target_at_utc':at.isoformat(),
                                       'target_at_wib':ts(at),'current_value':current,'predicted_value':prediction,
                                       'expected_change':None if prediction is None else prediction-current,'interval':band,
                                       'readiness':'unavailable' if why else 'baseline_only' if fallback else spec['readiness'],
                                       'method':None if why else method,'reason_code':why or fallback})

    result['risk'] = []
    thresholds = cfg['research_thresholds']
    for p in (*PARAMETERS,'overall'):
        ranges = {p:thresholds[p]} if p!='overall' and p in thresholds else thresholds if p=='overall' else {}
        known = bool(ranges) and all(row[q].notna().iloc[-1] for q in ranges)
        active = any(bool(outside(row[q],lim).iloc[-1]) for q,lim in ranges.items()) if known else None
        for h in HORIZONS:
            spec = bundle['risk'].get(f'{p}:{h}')
            rr = {'parameter':p,'horizon_minutes':h,'probability':None,'risk_category':None,'active_violation':None,
                  'research_current_outside':active,'research_score':None,'research_warning':None,
                  'threshold_policy_version':cfg['risk_registry_version'],'threshold_approval':'RESEARCH_ONLY_UNAPPROVED',
                  'probability_reliability':'UNAVAILABLE','method':spec['algorithm'] if spec else None,
                  'readiness':'experimental' if spec else 'insufficient_data','coverage':list(ranges),
                  'coverage_scope':'FOUR_PARAMETER_RESEARCH_UNION' if p=='overall' and len(ranges)==4 else 'PARTIAL_MEASURED' if p=='overall' else 'PARAMETER',
                  'reason_codes':['RESEARCH_ONLY_UNAPPROVED']}
            if not spec:
                rr['reason_codes'].append('INSUFFICIENT_INDEPENDENT_EVENTS')
            elif not shadow_allowed or mode=='operational':
                rr['reason_codes'].append('RESEARCH_OUTPUT_NOT_AUTHORIZED')
            elif model_reason or not known or not row.warm.iloc[-1] or active:
                rr['reason_codes'].append('ACTIVE_VIOLATION' if active else model_reason or 'INSUFFICIENT_HISTORY')
            else:
                try:
                    score,warning = risk_scores(spec,row,bundle['forecasts'])
                    score = float(score[0])
                    if not 0<=score<=1:
                        raise ValueError('invalid score')
                    rr.update(research_score=score,research_warning=bool(warning[0]),
                              probability_reliability=spec['calibration_status'],score_threshold=spec['cutoff'])
                except (ValueError,RuntimeError,KeyError):
                    log.exception('Research inference failure for %s/%d',p,h)
                    rr['reason_codes'].append('MODEL_ERROR')
            result['risk'].append(rr)
    return result


def redact(result):
    public = copy.deepcopy(result)
    for row in public['risk']:
        for key in ('research_score','research_warning','research_current_outside','score_threshold'):
            row.pop(key,None)
    return public
