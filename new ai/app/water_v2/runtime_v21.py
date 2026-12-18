"""V2.1 additive API fields for alert episodes and research onset risk."""
import logging

import pandas as pd

from . import events_v21, risk_v21
from .data import PARAMETERS, outside

logger = logging.getLogger(__name__)


def add_events(result, clean, base, enriched, bundle, available, stale):
    policy = bundle['policy']
    config = bundle['optimized_policy']
    signals,_ = events_v21.detect(clean,base,enriched,bundle['anomaly'] if available else None,policy,config)
    rows,_ = events_v21.episodes(clean.index,clean.segment,signals,bundle['pond_id'],config['anomaly_events'])
    active = [x for x in rows if x['state']=='active'] if not stale else []
    now = clean.index[-1].isoformat()
    result.update(affected_parameters=sorted({x['parameter'] for x in active if x['parameter'] in PARAMETERS}),
                  reasons_by_category={p:[k.upper() for k,v in rs.items() if v.iloc[-1]] for p,rs in signals.items()},
                  active_events=active, recent_recoveries=[x for x in rows if x['end_utc']==now and x['state']=='recovered'],
                  notification_events=[x for x in active if x['notify'] and x['confirmed_utc']==now],
                  severity=max((x['severity'] for x in active),default=None,key={'review':0,'elevated_review':1,'high':2}.get),
                  operational_alert_available=bool(policy['operational_thresholds']),
                  event_id_scope='REQUEST_HISTORY_WITH_REPLAY_DEDUPLICATION_KEY')


def enforce_horizon_consistency(rows):
    for p in PARAMETERS:
        exposed = [x for x in rows if x['parameter']==p and x['probability'] is not None]
        if any(a['probability']>b['probability'] for a,b in zip(exposed,exposed[1:])):
            for row in exposed:
                row.update(probability=None,risk_category=None,probability_reliability='WITHHELD_HORIZON_INCONSISTENCY')
                row['reason_codes'].append('INCONSISTENT_CUMULATIVE_PROBABILITY')


def add_research_risk(rows, enriched, bundle, available, payload, now, enabled):
    config = bundle['optimized_policy']
    for row in rows:
        p,h = row['parameter'],row['horizon_minutes']
        limits = config['research_thresholds'].get(p)
        spec = bundle['risk'].get(f'{p}:{h}')
        quality = enriched[p].notna() if p in PARAMETERS else pd.Series(False,index=enriched.index)
        row.update(threshold_policy_version=config['risk_registry_version'],
                   threshold_approval=limits['approval'] if limits else 'UNAVAILABLE',
                   probability_reliability='UNAVAILABLE',research_score=None,research_warning=None,
                   research_current_outside=None,prediction_at_utc=now.isoformat(),
                   measurement_coverage={'parameter':p,'warm_history':bool(enriched.warm.iloc[-1]),'valid_rows':int(quality.sum()),'rows':len(enriched)})
        if not limits:
            row['reason_codes'] = ['FULL_FOUR_PARAMETER_EVENT_UNAVAILABLE' if p=='overall' else 'UNIT_OR_THRESHOLD_UNCONFIRMED']
            continue
        if not spec:
            row.update(readiness='insufficient_data',reason_codes=['INSUFFICIENT_DISTINCT_EPISODES'])
            continue
        row.update(readiness='experimental',method=spec['algorithm'],reason_codes=['RESEARCH_ONLY_UNAPPROVED'])
        if not enabled or payload.mode!='historical_replay':
            row['reason_codes'].append('RESEARCH_REPLAY_OPT_IN_REQUIRED')
            continue
        if not available or not quality.iloc[-1] or not enriched.warm.iloc[-1]:
            row['reason_codes'].append('MODEL_OR_VALID_HISTORY_UNAVAILABLE')
            continue
        sample = enriched.tail(1)
        active = bool(outside(sample[p],limits).iloc[0])
        row['research_current_outside'] = active
        if active:
            row['reason_codes'].append('ONGOING_OR_UNCONFIRMED_VIOLATION_EXCLUDED')
            continue
        try:
            score = float(risk_v21.prob(spec,sample)[0])
            if not 0<=score<=1:
                raise ValueError('Risk score outside probability range')
            warning = bool(risk_v21.rule_scores(spec,sample,bundle['forecasts'])['model_b_grid_warning'][0])
        except (ValueError,RuntimeError,KeyError):
            logger.exception('Research risk inference failed for %s +%s',p,h)
            row['reason_codes'].append('MODEL_ERROR')
            continue
        row.update(research_score=score, research_warning=warning, probability_reliability=spec['probability_status'])
        if spec['sigmoid'] is not None:
            row.update(probability=score,risk_category='RESEARCH_ELEVATED' if score>=spec['cutoff'] else 'RESEARCH_BELOW_ALERT_THRESHOLD')
    enforce_horizon_consistency(rows)
