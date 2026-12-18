from copy import deepcopy
from pathlib import Path

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from app.water_v3.adapters import csv_readings
from app.water_v3.api import app
from app.water_v3.model import load
from app.water_v3.release import infer,load_policy,public_view

ROOT=Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'artifacts/v3.0.0-shadow'


@pytest.fixture(scope='module')
def sample():
    rows=[r['reading'] for r in csv_readings(ROOT/'examples/replay_sample.csv')]
    observed=pd.Timestamp(rows[-1]['created_at'])
    return rows,observed


@pytest.fixture(scope='module')
def bundle():
    return load(ARTIFACT)[0]


def test_all_actual_forecasts_risk_and_anomaly_outputs(sample,bundle):
    rows,observed=sample
    v=infer(rows,'catfish_control',observed,observed,'historical_replay',bundle,True)
    assert len(v['anomaly']['parameters'])==4
    assert set(v['anomaly']['parameters'])=={'ph','temperature','turbidity','tds'}
    assert len(v['forecast'])==12 and all(r['predicted_value'] is not None for r in v['forecast'])
    assert len(v['risk'])==15 and all(0<=r['risk_score']<=100 and r['risk_probability'] is None for r in v['risk'])
    selected=[r for r in v['risk'] if r['parameter'] in {'tds','turbidity','overall'}]
    assert all(r['score_type']=='heuristic' for r in selected)
    for p in ('tds','turbidity','overall'):
        values=[r['risk_score'] for r in selected if r['parameter']==p]
        assert len(values)==3 and values==sorted(values)
    assert all(r['interval'] is None and r['interval_status']=='UNAVAILABLE_UNVALIDATED_COVERAGE' for r in v['forecast'])


def test_short_history_stale_and_partial_are_distinct(sample,bundle):
    rows,observed=sample
    one=infer(rows[-1:],'catfish_control',observed,observed,'shadow',bundle,False)
    assert all(r['predicted_value'] is not None and r['method']=='persistence' for r in one['forecast'])
    assert all(r['score_type']=='heuristic' for r in one['risk'])
    bad=[*rows[:-1],{**rows[-1],'tds':None,'ph':15.}]
    partial=infer(bad,'catfish_control',observed,observed,'shadow',bundle,False)
    assert partial['anomaly']['parameters']['ph']['status']=='invalid_data'
    assert partial['anomaly']['parameters']['tds']['status']=='insufficient_data'
    assert all(r['predicted_value'] is not None for r in partial['forecast'] if r['parameter'] in {'temperature','turbidity'})
    assert all(r['risk_score'] is None for r in partial['risk'] if r['parameter'] in {'ph','tds'})
    assert all(set(r['coverage'])=={'temperature','turbidity'} for r in partial['risk'] if r['parameter']=='overall')
    later=observed+pd.Timedelta(hours=1)
    stale=infer(rows,'catfish_control',later,later,'shadow',bundle,False)
    assert stale['anomaly']['status']=='invalid_data' and stale['data_quality']=='STALE'
    assert all(r['predicted_value'] is None for r in stale['forecast'])
    assert all(r['risk_score'] is None for r in stale['risk'])


def test_policy_change_disables_mismatched_classifier_without_disabling_indicators(sample,bundle):
    rows,observed=sample
    policy=load_policy()
    bound=policy['pond_thresholds']['catfish_control']['temperature']
    bound['maximum']=29.5
    changed=infer(rows,'catfish_control',observed,observed,'shadow',bundle,True,policy)
    for r in changed['risk']:
        if r['parameter'] in {'temperature','overall'}:
            assert r['risk_score'] is not None and r['classifier'] is None
    outside_scope=infer(rows,'other_pond',observed,observed,'shadow',bundle,False,policy)
    assert all(r['method']=='persistence' for r in outside_scope['forecast'])
    assert all(r['risk_score'] is None for r in outside_scope['risk'])
    assert all('research_score' not in r for r in public_view(changed,policy)['risk'])


def test_optional_regressor_falls_back_and_retains_other_estimators(sample,bundle):
    rows,observed=sample
    modified=deepcopy(bundle)
    modified['forecasts']['temperature:30']['model']=None
    result=infer(rows,'catfish_control',observed,observed,'shadow',modified,False)
    indexed={(r['parameter'],r['horizon_minutes']):r for r in result['forecast']}
    bad=indexed['temperature',30]
    assert bad['method']=='persistence' and bad['fallback'] and bad['reason_code']=='MODEL_COMPONENT_UNAVAILABLE'
    assert indexed['temperature',60]['forecast_kind']=='trained_ml'


def test_missing_bundle_returns_graceful_health_and_usable_fallback(tmp_path,monkeypatch,sample):
    rows,observed=sample
    monkeypatch.setenv('FISCYCLE_V3_DB',str(tmp_path/'fallback.sqlite3'))
    monkeypatch.setenv('FISCYCLE_V3_ARTIFACTS',str(tmp_path/'missing-artifacts'))
    monkeypatch.setenv('FISCYCLE_V3_INGEST_TOKEN','pytest-final-backend')
    monkeypatch.setenv('FISCYCLE_V3_RESEARCH_TOKEN','pytest-final-research')
    monkeypatch.delenv('FISCYCLE_FINAL_POLICY',raising=False)
    with TestClient(app) as client:
        health=client.get('/health')
        assert health.status_code==503 and health.json()['artifact_status']=='UNAVAILABLE_RULES_ONLY'
        response=client.post('/predict/all?view=grouped',headers={'Authorization':'Bearer pytest-final-research'},
                             json={'pool_id':'catfish_control','mode':'historical_replay','as_of':observed.isoformat(),'readings':rows})
        assert response.status_code==200,response.text
        value=response.json()
        assert len(value['forecast'])==4 and all(r['method']=='persistence' for g in value['forecast'].values() for r in g.values())
        assert len(value['risk'])==5 and all(r['score_type']=='heuristic' for g in value['risk'].values() for r in g.values())
        flat={'pool_id':'catfish_control','observed_at':observed.isoformat(),'ph':7.,'temperature':27.,'tds':195.,'turbidity':12.}
        headers={'Authorization':'Bearer pytest-final-backend'}
        accepted=client.post('/ingest/sensor',headers=headers,json=flat)
        assert accepted.status_code==202,accepted.text
        resent=client.post('/ingest/sensor',headers=headers,json=flat)
        assert resent.status_code==202 and resent.json()['duplicate']
