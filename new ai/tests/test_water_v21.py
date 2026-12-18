from types import SimpleNamespace

import numpy as np
import pandas as pd

from app.water_v2.data import engineer, prepare, read_policy
from app.water_v2.events_v21 import episodes
from app.water_v2.optimization import enrich, policy, values
from app.water_v2.risk_v21 import target
from app.water_v2.runtime_v21 import add_research_risk, enforce_horizon_consistency


def observations(n):
    return pd.DataFrame({'created_at':pd.date_range('2026-12-08',periods=n,tz='UTC',freq='2min'),
                         'pool_id':'fixture','ph':7+np.arange(n)/1000,'tds':200,'turbidity':4,'temperature':28})


def test_enriched_window_causal_at_prefix():
    prior = read_policy()
    raw = observations(800)
    partial = prepare(raw.iloc[:750],prior)
    raw.loc[750:,'ph'] = 11
    full = prepare(raw,prior)
    first = enrich(partial,engineer(partial,prior),prior)
    joined = enrich(full,engineer(full,prior),prior)
    pd.testing.assert_frame_equal(first,joined.loc[first.index],check_freq=False)


def test_event_confirmation_recovery_hysteresis_and_cooldown():
    idx = observations(15).created_at
    indicator = pd.Series([0,1,1,1,0,1,0,0,0,1,1,1,0,0,0],index=idx,dtype=bool)
    result,_ = episodes(pd.DatetimeIndex(idx),pd.Series(0,index=idx),{'ph':{'unusual_temporal':indicator}},'fixture',policy()['anomaly_events'])
    assert len(result)==2
    assert result[0]['start_utc']==idx.iloc[1].isoformat()
    assert result[0]['confirmed_utc']==idx.iloc[3].isoformat()
    assert result[0]['end_utc']==idx.iloc[8].isoformat()
    assert result[0]['notify'] is True and result[1]['notify'] is False
    assert result[0]['event_id']!=result[1]['event_id']


def test_event_does_not_confirm_across_a_gap():
    idx = pd.DatetimeIndex(observations(4).created_at)
    events,_ = episodes(idx,pd.Series([0,0,1,1]),{'ph':{'unusual_temporal':pd.Series(True,index=idx)}},'fixture',policy()['anomaly_events'])
    assert not events


def test_risk_counts_close_onsets_as_one_cluster_and_excludes_active():
    src = observations(30)
    src.loc[4:6,'ph'] = 9
    src.loc[10:12,'ph'] = 9
    clean = prepare(src,read_policy())
    y,_,ids,clusters = target(clean,'ph',{'minimum':6.5,'maximum':8},15,read_policy(),policy())
    assert y.iloc[4:7].isna().all()
    assert ids.nunique()==1 and len(clusters)==1 and y.eq(1).sum()>1


def test_risk_horizon_inconsistency_is_withheld():
    rows = [{'parameter':'ph','probability':v,'risk_category':'research','reason_codes':[]} for v in (.41,.33,.72)]
    enforce_horizon_consistency(rows)
    assert all(r['probability'] is None for r in rows)
    assert all(r['probability_reliability']=='WITHHELD_HORIZON_INCONSISTENCY' for r in rows)


def test_research_risk_blocked_in_realtime_even_with_opt_in():
    limits = policy()['research_thresholds']['ph']
    rows = [dict(parameter='ph',horizon_minutes=30,probability=None)]
    t = pd.Timestamp.now(tz='UTC')
    bundle = {'optimized_policy':policy(),'risk':{'ph:30':{'limits':limits,'algorithm':'fixture'}}}
    features = pd.DataFrame({'ph':[7.0],'warm':[True]},index=[t])
    add_research_risk(rows,features,bundle,True,SimpleNamespace(mode='realtime'),t,True)
    assert rows[0]['probability'] is None and rows[0]['research_score'] is None
    assert 'RESEARCH_REPLAY_OPT_IN_REQUIRED' in rows[0]['reason_codes']


def test_forecast_baseline_with_missing_lag_uses_observation():
    x = pd.DataFrame({'tds':[123.], 'tds_same_hour':[np.nan]})
    spec = {'parameter':'tds','horizon':60,'kind':'seasonal','model':None}
    assert values(spec,x)[0]==123.
