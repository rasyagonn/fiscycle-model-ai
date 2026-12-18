from datetime import timedelta

from fastapi.testclient import TestClient
import numpy as np
import pandas as pd
import pytest

from app.water_v2.api import app
from app.water_v2.data import engineer, feature_columns, forecast_pairs, prepare, read_policy
from app.water_v2.risk import feasibility, parameter_labels


@pytest.fixture
def policy():
    return read_policy()


def readings(n=110, freq='126s'):
    t = pd.date_range('2026-12-06T00:00:00Z', periods=n, freq=freq)
    return pd.DataFrame({'created_at':t, 'pool_id':'qa_fixture','ph':7.0+np.arange(n)/1000,
                         'temperature':28., 'tds':300., 'turbidity':4.})


def test_future_edits_cannot_change_features_and_tds_ablation_removes_interactions(policy):
    raw = readings()
    prefix = engineer(prepare(raw.iloc[:70], policy), policy)
    raw.loc[70:, ['ph','temperature','tds','turbidity']] = [0.5,35,900,97]
    full = engineer(prepare(raw, policy), policy)
    pd.testing.assert_frame_equal(prefix, full.iloc[:70], check_freq=False)
    assert not any('tds' in c for c in feature_columns(full,'no_tds'))
    assert not any(c.startswith('diag_') for c in feature_columns(full))


def test_bad_values_gap_and_real_elapsed_time(policy):
    frame = readings(240)
    frame.loc[90, 'temperature'] = -127
    frame.loc[130:, 'created_at'] += pd.Timedelta(minutes=65)
    clean = prepare(frame, policy)
    feat = engineer(clean, policy)
    pairs = forecast_pairs(clean, feat, 'temperature', 30, policy)
    assert clean.temperature_qa.iloc[90] == 'INVALID'
    assert clean.segment.iloc[129] != clean.segment.iloc[130]
    assert not feat.warm.iloc[130] and pd.isna(feat.temperature_lag5.iloc[130])
    assert len(pairs)>0
    assert (pairs.target_at-pairs.ideal_target_at).abs().le(pd.Timedelta(seconds=90)).all()
    for origin, target in zip(pairs.index, pairs.target_at, strict=True):
        assert clean.loc[origin:target,'temperature'].notna().all()
        assert clean.at[origin,'segment'] == clean.at[target,'segment']
    assert (pairs.ideal_target_at+pd.Timedelta(seconds=90) <= clean.index[-1]).all()


def test_episode_onset_active_and_censored_labels(policy):
    source = readings(35, '2min')
    source.loc[6:9,'ph'] = 9.0
    source.loc[27:28,'ph'] = 9.0
    source.loc[29,'ph'] = np.nan
    clean = prepare(source, policy)
    y, episodes = parameter_labels(clean, 'ph', {'maximum':8.5}, 10, policy)
    assert len(episodes) == 1
    assert y.iloc[0] == 0 and y.iloc[1] == 1
    assert pd.isna(y.iloc[6]) and y.iloc[10] == 0
    assert pd.isna(y.iloc[23]) and pd.isna(y.iloc[-1])
    assert len(feasibility(clean, policy)) == 15
    assert all(x['positive'] is None and x['unknown']==len(clean) for x in feasibility(clean, policy))


def test_gaps_and_left_censored_episode_do_not_count_as_new_onsets(policy):
    source = readings(30, '2min')
    source.loc[12:, 'created_at'] += pd.Timedelta(hours=1)
    source.loc[12:15, 'ph'] = 9
    clean = prepare(source, policy)
    y, episodes = parameter_labels(clean, 'ph', {'maximum':8.5}, 30, policy)
    assert not episodes
    assert pd.isna(y.iloc[11]) and pd.isna(y.iloc[12])


def test_api_without_bundle_validates_schema_flags_stale_and_abstains(monkeypatch):
    monkeypatch.delenv('FISCYCLE_WATER_V2_ARTIFACTS', raising=False)
    monkeypatch.setenv('FISCYCLE_AI_SERVICE_TOKEN', 'qa-fixture-token')
    with TestClient(app) as c:
        assert c.get('/health').json()['bundle_status'] == 'NOT_CONFIGURED'
        assert c.get('/models/status').status_code == 401
        headers = {'Authorization':'Bearer qa-fixture-token'}
        now = pd.Timestamp('2026-12-06T01:00Z')
        reading = dict(created_at=(now-timedelta(hours=1)).isoformat(), ph=16, temperature=-127, tds=8, turbidity=None)
        body = dict(pool_id='qa_fixture', mode='historical_replay', as_of=now.isoformat(), readings=[reading])
        response = c.post('/predict/all', json=body, headers=headers)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['data_quality']=='STALE'
        assert result['parameter_quality']['ph']=='INVALID'
        assert all(r['predicted_value'] is None for r in result['forecast'])
        assert all(r['probability'] is None for r in result['risk'])
        assert result['prediction_at_wib'].endswith('+07:00')
        body['as_of'] = '2026-12-05T23:59:00Z'
        assert c.post('/predict/all', json=body, headers=headers).status_code==422


def test_corrupt_bundle_degrades_without_loading_pickle(monkeypatch,tmp_path):
    (tmp_path/'bundle.joblib').write_bytes(b'invalid')
    (tmp_path/'freeze.json').write_text('{"sha256_bundle":"wrong"}')
    monkeypatch.setenv('FISCYCLE_WATER_V2_ARTIFACTS',str(tmp_path))
    monkeypatch.setenv('FISCYCLE_AI_SERVICE_TOKEN','qa-fixture-token')
    with TestClient(app) as client:
        health = client.get('/health').json()
        assert health['anomaly_rules'] and not health['ready']
        assert health['bundle_status']=='LOAD_FAILED'
