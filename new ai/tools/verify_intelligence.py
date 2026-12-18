"""Verify a new release over local HTTP with an isolated database and real historical readings."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import httpx

ROOT=Path(__file__).resolve().parents[1]


def write(file, data):
    file.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--quick', action='store_true', help='Check API contract without streaming all records.')
    args=parser.parse_args()
    output=args.output.resolve()
    output.mkdir(parents=True,exist_ok=True)
    cache=ROOT/'.cache'
    cache.mkdir(exist_ok=True)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    research=secrets.token_urlsafe(32)
    env={key:val for key,val in os.environ.items() if not key.startswith('FISCYCLE_')}
    env.update(FISCYCLE_V3_INGEST_TOKEN=secrets.token_urlsafe(32),FISCYCLE_V3_RESEARCH_TOKEN=research,
               FISCYCLE_V3_REPLAY_INGEST='1',FISCYCLE_V3_WORKER_SECONDS='0.1',
               OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='2',LOKY_MAX_CPU_COUNT='2')
    headers={'Authorization':f'Bearer {research}'}
    with tempfile.TemporaryDirectory(prefix='intelligence-verification-',dir=cache) as temp:
        env['FISCYCLE_V3_DB']=str(Path(temp)/'verification.sqlite')
        command=[sys.executable,'-m','uvicorn','app.water_v3.api:app','--host','127.0.0.1','--port',str(port)]
        log_path=output/'uvicorn.log'
        with log_path.open('wb') as log:
            server=subprocess.Popen(command,env=env,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
            try:
                with httpx.Client(base_url=url,timeout=15,trust_env=False) as client:
                    for _ in range(150):
                        if server.poll() is not None:
                            raise RuntimeError(f'Local server exited. Inspect {log_path.name}.')
                        try:
                            health=client.get('/health')
                            if health.is_success:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(.1)
                    else:
                        raise RuntimeError('Local server did not become ready')
                    assert health.json()['trajectory_artifact_status']=='VERIFIED'
                    status=client.get('/models/status',headers=headers)
                    status.raise_for_status()
                    body=status.json()
                    assert body['trajectory']['targets']==160 and len(body['forecast'])==12 and len(body['risk'])==15
                    assert client.get('/models/status').status_code==401
                    write(output/'HEALTH_MODELS.json',{'scope':'ISOLATED_LOCAL_HTTP','health':health.json(),'models_status':body})
                    if args.quick:
                        fixture=json.loads((ROOT/'reports/intelligence/demo/predict_all_request.json').read_text(encoding='utf-8'))
                        response=client.post('/predict/all?view=grouped',json=fixture,headers=headers)
                        response.raise_for_status()
                        result=response.json()
                        assert sum(len(x['points']) for x in result['forecast_trajectory'].values())==160
                        assert len(result['risk']['overall'])==3
                        write(output/'predict_all_actual.json',result)
                        print('Isolated archive HTTP PASS',flush=True)
                if not args.quick:
                    subprocess.run([sys.executable,'tools/verify_final_http.py','--base-url',url,'--output',str(output)],
                                   cwd=ROOT,env=env,check=True,timeout=460)
            finally:
                server.terminate()
                server.wait(timeout=10)


if __name__=='__main__':
    main()
