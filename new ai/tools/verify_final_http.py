"""Verify the final contract on real CSV records over Uvicorn HTTP, and save evidence."""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import time

import httpx
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.water_v3.adapters import csv_readings
from app.water_v3.model import UNITS

PARAMETERS=tuple(UNITS)
HORIZONS={'30','60','120'}


def write(out,name,value):
    (out/name).write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')


def verify(result):
    for p in PARAMETERS:
        assert result['anomaly']['parameters'][p]['status'] in {'normal','warning','anomaly'},p
        forecast=result['forecast'][p]
        assert set(forecast)==HORIZONS
        for row in forecast.values():
            assert row['status']=='available' and math.isfinite(row['predicted_value']) and row['method'],row
            assert row['unit']==UNITS[p] and row['issued_at'] and row['model_version'],row
    for p in (*PARAMETERS,'overall'):
        group=result['risk'][p]
        assert set(group)==HORIZONS
        for row in group.values():
            assert row['status']=='available' and math.isfinite(row['risk_score']) and 0<=row['risk_score']<=100,row
            assert row['risk_probability'] is None and row['probability'] is None,row
            assert row['risk_level'] in {'low','moderate','high'} and row['method'] and row['threshold_policy_version'],row
            if p in {'turbidity','tds','overall'}:
                assert row['score_type']=='heuristic',row
    assert set(result['risk']['overall']['120']['coverage'])==set(PARAMETERS)
    if 'forecast_trajectory' in result:
        assert set(result['forecast_trajectory'])==set(PARAMETERS)
        for p,curve in result['forecast_trajectory'].items():
            assert [r['horizon_minutes'] for r in curve['points']]==list(range(3,121,3))
            assert all(math.isfinite(r['predicted_value']) for r in curve['points'])
            assert all(curve['points'][int(h)//3-1]['predicted_value']==r['predicted_value']
                       for h,r in result['forecast'][p].items())
            assert result['anomaly']['parameters'][p]['reason_evidence']
            risk=result['risk'][p]['30']
            heuristic=risk['heuristic_indicator']
            assert len(heuristic['forecast_points_used'])==10
            assert abs(sum(heuristic['score_components'].values())-heuristic['score'])<.0001


def matrix(result):
    output=['# Matriks uji fungsional final','', 'Data historis asli. PASS menunjukkan nilai terhitung melalui HTTP untuk request uji.',
            '', '| Model A | Implementasi | Hasil | Status |','|---|---|---|---|']
    for p,row in result['anomaly']['parameters'].items():
        output.append(f"| {p} | {row['method']} | {row['status']} | PASS |")
    output+=['','| Model B | Menit | Metode | Fallback tersedia | Aktual API | Readiness | Status |','|---|---:|---|---|---:|---|---|']
    for p,targets in result['forecast'].items():
        for h,row in targets.items():
            output.append(f"| {p} | {h} | {row['method']} | Persistence | {row['predicted_value']:.4f} {row['unit']} | {row['readiness']} | PASS |")
    output+=['','| Model C | Menit | Metode | Skor | Tipe | Probabilitas | Readiness | Status |','|---|---:|---|---:|---|---|---|---|']
    for p,targets in result['risk'].items():
        for h,row in targets.items():
            output.append(f"| {p} | {h} | {row['method']} | {row['risk_score']:.2f} | {row['score_type']} | null | {row['readiness']} | PASS |")
    return '\n'.join(output)+'\n'


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--csv',type=Path,default=Path('examples/replay_sample.csv'))
    ap.add_argument('--base-url',default='http://127.0.0.1:8003')
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    records=list(csv_readings(args.csv))
    assert len(records)>=110 and len({r['pool_id'] for r in records})==1
    pond=records[0]['pool_id']
    acceptable=[]
    for i,r in enumerate(records):
        q=r['reading']
        if i>=35 and all(q[p] is not None for p in PARAMETERS) and 6.5<=q['ph']<=8 and 25<=q['temperature']<=30 and q['tds']<=506 and q['turbidity']<=88.8:
            acceptable.append(i)
    if not acceptable:
        raise ValueError('No suitably warm origin within all configured default research ranges')
    tail=[r['reading'] for r in records[:acceptable[-1]+1]]
    request={'pool_id':pond,'mode':'historical_replay','as_of':tail[-1]['created_at'],'readings':tail}
    tokens={k:os.getenv(k) for k in ('FISCYCLE_V3_RESEARCH_TOKEN','FISCYCLE_V3_INGEST_TOKEN')}
    token_file=Path('.cache/final-local-secrets.json')
    if token_file.is_file():
        tokens={key:value or json.loads(token_file.read_text(encoding='utf-8'))[key] for key,value in tokens.items()}
    research={'Authorization':'Bearer '+tokens['FISCYCLE_V3_RESEARCH_TOKEN']}
    backend={'Authorization':'Bearer '+tokens['FISCYCLE_V3_INGEST_TOKEN']}
    paths=[]
    started=time.monotonic()
    with httpx.Client(base_url=args.base_url,timeout=45) as client:
        health=client.get('/health'); health.raise_for_status(); assert health.json()['ready']
        paths.append('/health')
        models=client.get('/models/status',headers=research); models.raise_for_status()
        assert len(models.json()['forecast'])==12 and len(models.json()['risk'])==15
        paths.append('/models/status')
        complete=client.post('/predict/all?view=grouped',headers=research,json=request);complete.raise_for_status()
        result=complete.json();verify(result)
        assert any(r['score_type']=='raw_classifier_score' for p in PARAMETERS for r in result['risk'][p].values())
        paths.append('/predict/all')
        for name,count in [('anomaly',4),('forecast',12),('risk',15)]:
            one=client.post('/predict/'+name,headers=research,json=request);one.raise_for_status()
            result_part=one.json()[name]
            assert len(result_part['parameters'] if name=='anomaly' else result_part)==count
            paths.append('/predict/'+name)
        shifted=pd.Timestamp.now(tz='UTC')-pd.Timestamp(request['as_of'])-pd.Timedelta(seconds=3)
        clock=[{**r,'created_at':(pd.Timestamp(r['created_at'])+shifted).isoformat()} for r in tail]
        realtime=client.post('/predict/all?view=grouped',headers=backend,json={'pool_id':pond,'mode':'realtime','readings':clock})
        realtime.raise_for_status(); verify(realtime.json())
        assert all(r['score_type']=='heuristic' for g in realtime.json()['risk'].values() for r in g.values())
        assert client.post('/predict/all',json=request).status_code==401
        for row in records:
            ingested=client.post('/ingest/sensor',headers=research,json={**row,'lane':'replay'})
            ingested.raise_for_status()
        paths.append('/ingest/sensor')
        duplicate=client.post('/ingest/sensor',headers=research,json={**records[-1],'lane':'replay'})
        duplicate.raise_for_status();assert duplicate.json()['duplicate']
        collision={**records[-1], 'reading':{**records[-1]['reading'],'tds':999999},'lane':'replay'}
        assert client.post('/ingest/sensor',headers=research,json=collision).status_code==409
        deadline=time.monotonic()+400
        while True:
            monitor=client.get('/monitoring/performance',headers=research,params={'pool_id':pond,'lane':'replay','days':1})
            monitor.raise_for_status()
            perf=monitor.json()
            evaluated_forecast=sum(x['evaluated'] for x in perf['forecast'])
            evaluated_risk=sum(x['evaluated'] for x in perf['risk'])
            if perf['operations']['completed']==len(records) and evaluated_forecast and len({(r['parameter'],r['horizon']) for r in perf['risk'] if r['evaluated']})==15:
                break
            if time.monotonic()>=deadline:
                raise RuntimeError(f'Replay did not finish: {perf["operations"]}, {evaluated_risk} risk outcomes')
            time.sleep(1)
        paths.append('/monitoring/performance')
        latest=client.get(f'/predictions/latest/{pond}',headers=research,params={'lane':'replay'}); latest.raise_for_status()
        assert latest.json()['sensor_record_id']==records[-1]['sensor_record_id']
        assert len(latest.json()['forecast'])==12 and all(r['risk_score'] is not None for r in latest.json()['risk'])
        if 'forecast_trajectory' in result:
            assert sum(len(x['points']) for x in latest.json()['forecast_trajectory'].values())==160
        history=client.get(f'/predictions/history/{pond}',headers=research,params={'lane':'replay','limit':5}); history.raise_for_status()
        assert len(history.json()['items'])==5
        event=client.get(f'/events/anomalies/{pond}',headers=research,params={'lane':'replay'}); event.raise_for_status()
        assert any(x['status']=='recovered' for x in event.json()['items'])
        paths+=['/predictions/latest','/predictions/history','/events/anomalies']
        write(args.output,'openapi.json',client.get('/openapi.json').json())
    write(args.output,'predict_all_actual.json',result)
    write(args.output,'predict_all_request.json',request)
    write(args.output,'replay_performance.json',perf)
    write(args.output,'http_verification.json',{'status':'PASS','endpoints':paths,'scope':'ACTUAL_CSV_REPLAY_OVER_LOCAL_HTTP',
          'anomaly_parameters':4,'forecasts':12,'risk_targets':15,'operational_probabilities':0,
          'trajectory_points':sum(len(x['points']) for x in result.get('forecast_trajectory',{}).values()),
          'real_time_contract_test':'VALID_HISTORICAL_VALUES_WITH_SHIFTED_TEST_CLOCK',
          'records':len(records),'evaluated_forecasts':evaluated_forecast,'evaluated_risk_scores':evaluated_risk,
          'event_recovery':True,'duplicate_rejected_as_new':True,'conflicting_duplicate_409':True,
          'latency_p95_ms':perf['operations']['latency_p95_ms'],'elapsed_seconds':round(time.monotonic()-started,2)})
    (args.output/'FUNCTIONAL_MATRIX.md').write_text(matrix(result),encoding='utf-8')
    print(f'PASS: 4 A, 12 B, 15 C · {len(records)} streamed · {evaluated_forecast} forecast and {evaluated_risk} risk outcomes',flush=True)


if __name__=='__main__':
    main()
