from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from threading import Thread
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
import pandas as pd

from app.water_v3.adapters import HttpCursorSource
from app.water_v3.api import app, poll
from app.water_v3.engine import Engine
from app.water_v3.model import UNITS, load
from app.water_v3.registry import register, switch
from app.water_v3.storage import Conflict, Storage, utc
from app.water_v3.risk import target
from app.water_v2.data import prepare

ROOT=Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'artifacts/v3.0.0-shadow'


@pytest.fixture(scope='module')
def bundle():
    return load(ARTIFACT)


def reading(t):
    return {'created_at':utc(t),'ph':7.3,'temperature':28.7,'tds':402.,'turbidity':12.}


def test_concurrent_ingestion_restart_and_immutable_sensor_conflict(tmp_path):
    db=tmp_path/'v3.sqlite3'
    store=Storage(db)
    start=pd.Timestamp('2026-12-08T10:00Z')
    args=('replay','catfish_control','1000',reading(start))
    with ThreadPoolExecutor(max_workers=6) as workers:
        results=list(workers.map(lambda _:store.ingest(*args),range(12)))
    assert sum(not x['duplicate'] for x in results)==1
    restored=Storage(db)
    assert restored.ingest(*args)['duplicate']
    with pytest.raises(Conflict):
        restored.ingest('replay','catfish_control','1000',{**reading(start),'tds':-3})
    assert restored.ingest('replay','catfish_control','999',reading(start-pd.Timedelta(minutes=2)))['state']=='late'
    assert restored.ingest('replay','other','1000',reading(start))['duplicate'] is False
    with restored.connect() as conn:
        assert len(restored.history(conn,'replay','catfish_control',utc(start-pd.Timedelta(minutes=5)),utc(start),utc(start-pd.Timedelta(minutes=1))))==1


def test_persistent_event_escalation_and_recovery(tmp_path,bundle):
    artifact,_=bundle
    db=tmp_path/'events.sqlite3'
    t=pd.Timestamp('2026-12-08T10:00Z')
    ids=[]
    for i in range(6):
        store=Storage(db)
        clock=utc(t+pd.Timedelta(minutes=2*i))
        evidence={'anomaly':{'status':'REVIEW','reason_codes':{'ph':['unusual_temporal'] if i<3 else []},'score':.7}}
        with store.connect(write=True) as conn:
            store.apply_events(conn,{'lane':'replay','pond':'fixture','observed':clock},evidence,artifact)
        ids+=evidence['anomaly']['candidate_notification_ids']
    assert len(ids)==1
    with Storage(db).connect() as conn:
        r=conn.execute('SELECT * FROM anomaly_events').fetchone()
        assert r['status']=='recovered' and r['event_id']==ids[0]
        assert r['confirmed_at']==utc(t+pd.Timedelta(minutes=4))


def test_review_registry_rejects_unreviewed_promotion(tmp_path,bundle):
    store=Storage(tmp_path/'registry.sqlite3')
    _,record=register(store,ARTIFACT,bootstrap=True)
    with pytest.raises(ValueError):
        switch(store,record['sha256_bundle'],'qa',rollback=True)
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM model_registry WHERE role='champion'").fetchone()[0]==1


def test_joint_labels_respect_active_and_censoring(bundle):
    model,_=bundle
    t=pd.date_range('2026-12-08',periods=35,freq='2min',tz='UTC')
    source=[{**reading(r),'pool_id':'catfish_control'} for r in t]
    for i in (6,7,8):
        source[i]['tds']=600
    clean=prepare(pd.DataFrame(source),model['policy'])
    labels,onsets,ids,_=target(clean,'overall',10,model['policy'],model['optimized_policy'])
    assert labels.iloc[1]==1 and onsets.iloc[0]==t[6]
    assert labels.iloc[6:9].isna().all()
    assert ids.nunique()==1 and pd.isna(labels.iloc[-1])


def test_live_shadow_score_persisted_and_publicly_redacted(tmp_path,monkeypatch):
    monkeypatch.setenv('FISCYCLE_V3_DB',str(tmp_path/'api.sqlite3'))
    monkeypatch.setenv('FISCYCLE_V3_ARTIFACTS',str(ARTIFACT))
    monkeypatch.setenv('FISCYCLE_V3_INGEST_TOKEN','testing-backend-role')
    monkeypatch.setenv('FISCYCLE_V3_RESEARCH_TOKEN','testing-research-role')
    monkeypatch.delenv('FISCYCLE_V3_SENSOR_FEED_URL',raising=False)
    monkeypatch.setenv('FISCYCLE_V3_REPLAY_INGEST','1')
    # Structural test: known valid values with a current clock. Actual accuracy is verified by the CSV replay.
    start=pd.Timestamp.now(tz='UTC')-pd.Timedelta(minutes=80)
    source=[reading(start+pd.Timedelta(minutes=2*i)) for i in range(41)]
    headers={'Authorization':'Bearer testing-backend-role'}
    researcher={'Authorization':'Bearer testing-research-role'}
    with TestClient(app) as c:
        assert c.get('/models/status').status_code==401
        status=c.get('/models/status',headers=headers).json()
        assert status['units']==UNITS and len(status['risk'])==15
        payload={'pool_id':'catfish_control','mode':'realtime','readings':source}
        direct=c.post('/predict/all',json=payload,headers=researcher)
        assert direct.status_code==200,direct.text
        assert any(r['research_score'] is not None for r in direct.json()['risk'])
        assert all(r['probability'] is None for r in direct.json()['risk'])
        assert all('research_score' not in r for r in c.post('/predict/risk',json=payload,headers=headers).json()['risk'])
        operational=c.post('/predict/risk',json={**payload,'mode':'operational'},headers=researcher).json()
        assert 'OPERATIONAL_RISK_NOT_AUTHORIZED' in operational['warnings']
        assert all(r['probability'] is None and r['research_score'] is None for r in operational['risk'])
        assert c.get('/monitoring/performance?pool_id=catfish_control&days=1',headers=headers).status_code==200
        assert c.post('/predict/all',json={**payload,'pool_id':'foreign'},headers=headers).status_code==403
        assert c.post('/ingest/sensor',json={'pool_id':'catfish_control','sensor_record_id':'1','reading':source[0]},headers=researcher).status_code==403
        accepted=c.post('/ingest/sensor',json={'pool_id':'catfish_control','sensor_record_id':'1','reading':source[0]},headers=headers)
        assert accepted.status_code==202,accepted.text
        @contextmanager
        def unavailable(*args,**kwargs):
            raise sqlite3.OperationalError('test database outage')
            yield
        with monkeypatch.context() as isolated:
            isolated.setattr(app.state.store,'connect',unavailable)
            assert c.get('/health').status_code==503


def test_forecast_evaluation_known_and_idempotent(tmp_path,bundle):
    b,m=bundle
    store=Storage(tmp_path/'evaluate.sqlite3')
    engine=Engine(store,b,m)
    path=ROOT/'data/data_control.csv'
    actual=pd.read_csv(path if path.is_file() else ROOT/'examples/replay_sample.csv').iloc[-100:]
    # Exercise evaluation SQL and exact tolerance using a short excerpt of real observations.
    from app.water_v3.storage import encode
    for i,row in enumerate(actual.iloc[:18].itertuples()):
        res=store.ingest('replay',row.pool_id,str(row.id),{'created_at':row.created_at,'ph':row.ph,'temperature':row.temperature,'tds':row.tds,'turbidity':row.turbidity})
        if i==0:
            first=res['sequence']; start=pd.Timestamp(row.created_at)
    cfg=b['optimized_policy']
    snap={'base':b['policy'],'research_thresholds':cfg['research_thresholds'],'risk_feasibility':cfg['risk_feasibility']}
    with store.connect(write=True) as db:
        db.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,?)',(first,b['version'],m['sha256_bundle'],utc(start),1.,'{}',encode(snap)))
        when=start+pd.Timedelta(minutes=30)
        db.execute('INSERT INTO prediction_targets VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (first,'forecast','temperature',30,utc(when),utc(when),27.,28.,25.,33.,None,None))
    assert engine.evaluate_due('replay')==1
    assert engine.evaluate_due('replay')==0
    with store.connect() as db:
        r=db.execute('SELECT * FROM evaluations').fetchone()
        assert r['status']=='evaluated' and r['actual'] is not None


def test_worker_persists_realtime_shadow_scores(tmp_path,bundle):
    b,m=bundle
    store=Storage(tmp_path/'shadow.sqlite3')
    runner=Engine(store,b,m)
    start=pd.Timestamp.now(tz='UTC')-pd.Timedelta(minutes=80,seconds=5)
    for i in range(41):
        last=store.ingest('live','catfish_control',str(i),reading(start+pd.Timedelta(minutes=2*i)))
    # The earlier persisted history represents observations already handled by the worker.
    with store.connect(write=True) as conn:
        conn.execute("UPDATE observations SET state='done' WHERE seq<>?",(last['sequence'],))
    assert runner.step()
    with store.connect() as conn:
        rows=conn.execute("SELECT COUNT(*) FROM prediction_targets WHERE domain='risk'").fetchone()[0]
        assert rows>0


def test_polling_adapter_auth_cursor_and_restart(tmp_path):
    requests=[]
    seen=pd.Timestamp.now(tz='UTC')-pd.Timedelta(seconds=30)
    item={'pool_id':'catfish_control','sensor_record_id':'committed-1','reading':reading(seen)}

    class Feed(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            assert self.headers['Authorization']=='Bearer local-feed-role'
            rows=[] if 'cursor=next' in self.path else [item]
            payload=json.dumps({'items':rows,'next_cursor':'next'}).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(('127.0.0.1',0),Feed) as server:
        worker=Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            location=f'http://127.0.0.1:{server.server_port}/feed'
            settings=SimpleNamespace(ponds={'catfish_control'})
            db=tmp_path/'cursor.sqlite3'
            for _ in range(2):
                poll(SimpleNamespace(store=Storage(db),settings=settings,feed=HttpCursorSource(location,'local-feed-role')))
            assert 'cursor=next' in requests[1]
            with Storage(db).connect() as conn:
                assert conn.execute('SELECT COUNT(*) FROM observations').fetchone()[0]==1
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_prediction_issued_after_onset_cannot_be_credited(tmp_path,bundle):
    model,manifest=bundle
    store=Storage(tmp_path/'issue-clock.sqlite3')
    engine=Engine(store,model,manifest)
    source=pd.date_range('2026-12-08',periods=35,freq='2min',tz='UTC')
    origin=source[2]
    for i,clock in enumerate(source):
        row=reading(clock)
        if i in (6,7,8):
            row['ph']=9.0
        entry=store.ingest('replay','catfish_control',str(i),row)
        if i==2:
            seq=entry['sequence']
    cfg=model['optimized_policy']
    from app.water_v3.storage import encode
    snap={'base':model['policy'],'research_thresholds':cfg['research_thresholds'],'risk_feasibility':cfg['risk_feasibility']}
    with store.connect(write=True) as db:
        db.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,?)',
                   (seq,model['version'],manifest['sha256_bundle'],utc(source[7]),1.,'{}',encode(snap)))
        target_clock=origin+pd.Timedelta(minutes=30)
        db.execute('INSERT INTO prediction_targets VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (seq,'risk','ph',30,utc(target_clock),utc(source[-1]),.8,None,None,None,1,.5))
    assert engine.evaluate_due('replay')==1
    with store.connect() as db:
        assert db.execute('SELECT status FROM evaluations').fetchone()[0]=='unknown_coverage_or_quality'
