"""Regression cases for the explainable three-minute trajectory and policy contract."""
import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.water_v3.api import app
from app.water_v3.model import UNITS, load
from app.water_v3.release import heuristic, infer, load_policy
from app.water_v3.trajectory import GRID, load_trajectory

ORIGIN = pd.Timestamp('2026-12-11T12:00:00Z')
POND = 'catfish_control'


@pytest.fixture(scope='module')
def bundles():
    base,_ = load('artifacts/v3.0.0-shadow')
    path,_ = load_trajectory()
    return base,path


def case(length=28, **columns):
    fixed={'ph':7.22,'temperature':27.3,'tds':321.,'turbidity':4.}
    return [{'created_at':(ORIGIN-pd.Timedelta(minutes=(length-i-1)*2.3)).isoformat(),
             **{p:columns[p](i) if p in columns else v+(i%3)*.001 for p,v in fixed.items()}}
             for i in range(length)]


def run(bundles, rows, date=ORIGIN, pond=POND):
    return infer(rows,pond,date,date,'historical_replay',bundles[0],False,load_policy(),bundles[1])


def test_grid_preserves_anchor_values_and_records_model_provenance(bundles):
    result=run(bundles,case())
    assert len(result['forecast'])==12 and len(result['risk'])==15
    for p,curve in result['forecast_trajectory'].items():
        assert curve['unit']==UNITS[p]
        assert [t['horizon_minutes'] for t in curve['points']]==list(GRID)
        assert all(np.isfinite(t['predicted_value']) for t in curve['points'])
        assert all(pd.Timestamp(t['target_at_utc'])==ORIGIN+pd.Timedelta(minutes=t['horizon_minutes']) for t in curve['points'])
        published={r['horizon_minutes']:r['predicted_value'] for r in result['forecast'] if r['parameter']==p}
        assert all(t['predicted_value']==published[t['horizon_minutes']]
                   for t in curve['points'] if t['horizon_minutes'] in published)
    assert any(r['forecast_kind']=='trained_ml' for r in result['forecast_trajectory']['temperature']['points']
               if r['horizon_minutes'] not in (30,60,120))
    assert result['forecast_trajectory']['turbidity']['points'][0]['reason_code']=='PRIOR_BENCHMARK_DEGRADATION'


def test_early_crossing_counts_even_if_endpoint_returns(bundles):
    cfg=load_policy()
    rule=cfg['pond_thresholds'][POND]['turbidity']
    frame=pd.DataFrame({'turbidity':[80.,80.,80.]},index=pd.date_range(end=ORIGIN,periods=3,freq='3min'))
    points=[{'horizon_minutes':h,'predicted_value':95. if h==6 else 80.,'interval':None,
             'target_at_utc':(ORIGIN+pd.Timedelta(minutes=h)).isoformat()} for h in GRID]
    risk=heuristic('turbidity',30,rule,frame,points,bundles[0]['policy'],cfg['score'])
    assert risk['first_forecast_crossing_minutes']==6 and risk['last_forecast_value']==80.
    assert risk['indicator_state']=='PREDICTED_CROSSING' and not risk['active_violation']
    assert risk['score']>=70 and len(risk['forecast_points_used'])==10
    assert abs(sum(risk['score_components'].values())-risk['score'])<.0001


def test_incident_reproduction_guard_and_versioned_policy(bundles,tmp_path):
    path=tmp_path/'unsafe.json'
    policy=load_policy()
    policy.pop('identifier')
    policy['pond_thresholds'][POND]['turbidity']['maximum']=8
    path.write_text(json.dumps(policy),encoding='utf-8')
    with pytest.raises(ValueError,match='margin exceeds'):
        load_policy(path)
    result=run(bundles,case(ph=lambda i:6.73,temperature=lambda i:29.7,turbidity=lambda i:3.,tds=lambda i:324.))
    targets={v['parameter']:v for v in result['risk'] if v['horizon_minutes']==30}
    assert targets['turbidity']['risk_score']==0.
    assert targets['turbidity']['threshold']['maximum']==88.8
    assert targets['overall']['risk_score']==max(targets[p]['risk_score'] for p in UNITS)
    assert all(v['risk_probability'] is None for v in targets.values())


def test_invalid_missing_stale_short_and_unmapped_pond_are_explicit(bundles):
    history=case(2,temperature=lambda i:-127,tds=lambda i:None)
    live=run(bundles,history)
    assert live['anomaly']['parameters']['temperature']['status']=='invalid_data'
    assert 'POSSIBLE_SENSOR_FAULT' in live['anomaly']['parameters']['temperature']['explanation_reason_codes']
    assert live['anomaly']['parameters']['tds']['status']=='insufficient_data'
    assert all(r['predicted_value'] is None for r in live['forecast_trajectory']['tds']['points'])
    assert live['forecast_trajectory']['ph']['points'][0]['reason_code']=='SHORT_HISTORY'
    stale=run(bundles,history,ORIGIN+pd.Timedelta(minutes=11))
    assert all(r['predicted_value'] is None for r in stale['forecast_trajectory']['ph']['points'])
    assert all(r['risk_score'] is None for r in stale['risk'])
    pond=run(bundles,case(),pond='second')
    assert pond['forecast_trajectory']['temperature']['points'][0]['reason_code']=='UNSEEN_POND'
    assert all(r['risk_score'] is None for r in pond['risk'])


def test_detection_reports_numeric_evidence_across_parameters(bundles):
    rows=case(tds=lambda i:600. if i==27 else 321.,turbidity=lambda i:120. if i==27 else 4.)
    result=run(bundles,rows)
    for p,before,now in [('tds',321.,600.),('turbidity',4.,120.)]:
        anomaly=result['anomaly']['parameters'][p]
        assert anomaly['status']=='anomaly' and 'SUDDEN_SPIKE' in anomaly['explanation_reason_codes']
        assert anomaly['previous_value']==before and anomaly['current_value']==now
        assert anomaly['numerical_evidence']['signed_change']==now-before
        assert len(anomaly['related_sensor_patterns'])==3 and anomaly['confirmed_causes']==[]


def test_public_http_keeps_quality_and_legacy_shape(tmp_path,monkeypatch):
    monkeypatch.setenv('FISCYCLE_V3_DB',str(tmp_path/'probe.sqlite'))
    monkeypatch.setenv('FISCYCLE_V3_RESEARCH_TOKEN','intelligence-local-test-research')
    headers={'Authorization':'Bearer intelligence-local-test-research'}
    payload={'pool_id':POND,'mode':'historical_replay','as_of':ORIGIN.isoformat(),'readings':case()}
    with TestClient(app) as client:
        response=client.post('/predict/all?view=grouped',json=payload,headers=headers)
        assert response.status_code==200
        body=response.json()
        assert len(body['forecast']['temperature'])==3
        assert len(body['forecast_trajectory']['temperature']['points'])==40
        assert body['data_quality']['status']=='VALID'
        assert body['risk']['turbidity']['30']['threshold']==body['risk_policy']['thresholds']['turbidity']
        assert client.get('/models/status',headers=headers).json()['trajectory']['targets']==160
