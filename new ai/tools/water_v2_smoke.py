"""Build a historical request from raw data and compare the API to frozen test output."""
import argparse
from pathlib import Path
import json
import math
import os

import httpx
import pandas as pd


def make_replay(csv_path, run_dir, reports_dir):
    freeze = json.loads((run_dir/'freeze.json').read_text(encoding='utf-8'))
    splits = freeze.get('split') or freeze['previous_split']
    predictions = pd.read_csv(reports_dir/'forecast_test_predictions.csv')
    predictions['origin_at'] = pd.to_datetime(predictions.origin_at, format='mixed', utc=True)
    shared = predictions.groupby('origin_at').size()
    origin = shared[shared.eq(12)].index[0]
    expected = {(r.parameter,r.horizon):r.prediction for r in predictions.loc[predictions.origin_at.eq(origin)].itertuples()}
    source = pd.read_csv(csv_path)
    source['created_at'] = pd.to_datetime(source.created_at,utc=True,format='mixed')
    visible = source.loc[source.created_at.between(pd.Timestamp(splits['test']['first_utc']),origin)].sort_values('created_at')
    columns = ['created_at','ph','temperature','tds','turbidity','ph_noise_mv','ph_mv','ph_mv_min',
               'ph_mv_max','rssi','turb_mv','uptime_s','psu_status']
    visible = visible[columns].copy()
    visible['created_at'] = visible.created_at.map(lambda t:t.isoformat())
    data = visible.astype(object).where(visible.notna(),None).to_dict('records')
    payload = {'pool_id':'catfish_control','mode':'historical_replay','as_of':origin.isoformat(),'readings':data}
    return payload, expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', type=Path, required=True)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--reports', type=Path, help='Defaults to the run directory')
    parser.add_argument('--base-url', default='http://127.0.0.1:8002')
    args = parser.parse_args()
    token = os.getenv('FISCYCLE_AI_SERVICE_TOKEN')
    headers = {'Authorization':'Bearer '+token} if token else None
    reports = args.reports or args.run
    payload, expected = make_replay(args.csv,args.run,reports)
    checks = []
    with httpx.Client(base_url=args.base_url, headers=headers,timeout=60) as client:
        assert client.get('/health').json()['ready']
        assert client.get('/docs').is_success
        assert len(client.get('/models/status').json()['forecast']) == 12
        checks.append('startup and model status')
        results = client.post('/predict/all',json=payload)
        results.raise_for_status()
        obj = results.json()
        forecasts = {(r['parameter'],r['horizon_minutes']):r['predicted_value'] for r in obj['forecast']}
        assert forecasts.keys() == expected.keys()
        assert all(math.isclose(forecasts[k],v,abs_tol=1e-9) for k,v in expected.items()), forecasts
        assert obj['anomaly']['scores'] and obj['prediction_at_wib'].endswith('+07:00')
        assert len(obj['risk'])==15 and all(r['probability'] is None for r in obj['risk'])
        if obj['version']=='water-v2.1.0-experimental':
            assert 'active_events' in obj['anomaly'] and 'notification_events' in obj['anomaly']
            assert all('threshold_approval' in r for r in obj['risk'])
        checks.append('12 frozen forecasts match offline values, real Isolation Forest and 15 explicit risk abstentions')
        for route,key in [('anomaly','anomaly'),('forecast','forecast'),('risk','risk')]:
            response = client.post('/predict/'+route,json=payload)
            assert response.is_success and response.json()[key]==obj[key]
        checks.append('specialized routes match unified route')
        stale = {**payload,'as_of':(pd.Timestamp(payload['as_of'])+pd.Timedelta(days=1)).isoformat()}
        response = client.post('/predict/all',json=stale)
        assert response.json()['data_quality']=='STALE'
        assert all(r['predicted_value'] is None for r in response.json()['forecast'])
        assert client.post('/predict/all',json={**payload,'as_of':'2026-11-01T00:00:00Z'}).status_code==422
        checks.append('one-day outage and future-input rejection')
        if token:
            with httpx.Client(base_url=args.base_url,timeout=30) as anonymous:
                assert anonymous.get('/models/status').status_code==401
            checks.append('missing token rejected')
    report = {'status':'PASS','tests':checks,'source':'ACTUAL_LOOPBACK_HTTP', 'forecast_matches':len(expected)}
    (reports/'api_smoke.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
