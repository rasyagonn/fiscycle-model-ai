"""Stream actual historical sensor records through authenticated HTTP ingestion."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import httpx
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.water_v3.adapters import csv_readings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',type=Path,default=Path('data/data_control.csv'))
    parser.add_argument('--base-url',default='http://127.0.0.1:8003')
    parser.add_argument('--since',default='2026-12-06T00:00:00Z')
    parser.add_argument('--rows',type=int,default=140)
    parser.add_argument('--output',type=Path,default=Path('.cache/v3_replay.json'))
    args=parser.parse_args()
    token=os.environ['FISCYCLE_V3_RESEARCH_TOKEN']
    since=pd.Timestamp(args.since)
    records=[]
    for row in csv_readings(args.csv):
        if pd.Timestamp(row['reading']['created_at'])<since:
            continue
        records.append({**row,'lane':'replay'})
        if len(records)==args.rows:
            break
    if len(records)!=args.rows or len({r['pool_id'] for r in records})!=1:
        raise ValueError('replay must contain enough history from one pond')
    pond=records[0]['pool_id']
    with httpx.Client(base_url=args.base_url,headers={'Authorization':'Bearer '+token},timeout=45) as client:
        client.get('/health').raise_for_status()
        for i,record in enumerate(records,1):
            response=client.post('/ingest/sensor',json=record)
            response.raise_for_status()
            if i%25==0:
                print(f'Accepted {i}/{len(records)} sensor messages',flush=True)
        repeated=client.post('/ingest/sensor',json=records[-1]); repeated.raise_for_status()
        assert repeated.json()['duplicate']
        conflict={**records[-1],'reading':{**records[-1]['reading'],'tds':999999}}
        assert client.post('/ingest/sensor',json=conflict).status_code==409
        params={'pool_id':pond,'lane':'replay','days':1}
        deadline=time.monotonic()+240
        while True:
            response=client.get('/monitoring/performance',params=params)
            response.raise_for_status(); result=response.json()
            if result['operations']['completed']>=len(records) and any(x['evaluated'] for x in result['forecast']) and any(x['evaluated'] for x in result['risk']):
                break
            if time.monotonic()>=deadline:
                raise RuntimeError(f'Worker did not complete replay: {result["operations"]}')
            time.sleep(1)
        latest=client.get(f'/predictions/latest/{pond}',params={'lane':'replay'}); latest.raise_for_status()
        one=latest.json()
        assert len(one['forecast'])==12 and len(one['risk'])==15
        assert any(x['predicted_value'] is not None for x in one['forecast'])
        assert all(x['probability'] is None for x in one['risk'])
        report={'status':'PASS','source':'ACTUAL_CSV_STREAM_REPLAY_NOT_LIVE','records_submitted':len(records),
                'duplicates_deduplicated':True,'conflicting_immutable_record_rejected':True,
                'latest_record_id':one['sensor_record_id'],'latest_forecast_targets':len(one['forecast']),
                'latest_risk_targets':len(one['risk']),'performance':result}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='performance'}|{'operations':result['operations'],
          'forecast_evaluations':sum(r['evaluated'] for r in result['forecast']),'risk_evaluations':sum(r['evaluated'] for r in result['risk'])}),flush=True)


if __name__=='__main__':
    main()
