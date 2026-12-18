"""Start a verified local runtime with private, generated credentials when needed."""
import argparse
import json
import os
from pathlib import Path
import secrets
import signal
import sys

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from app.water_v3.model import load, sha
from app.water_v3.release import load_policy
from app.water_v3.trajectory import load_trajectory


def local_tokens():
    keys=('FISCYCLE_V3_INGEST_TOKEN','FISCYCLE_V3_RESEARCH_TOKEN')
    if all(os.environ.get(k) for k in keys):
        return
    path=root/'.cache/final-local-secrets.json'
    path.parent.mkdir(exist_ok=True)
    try:
        fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd,'w',encoding='utf-8') as file:
            json.dump({key:secrets.token_urlsafe(32) for key in keys},file,indent=2)
    selected=json.loads(path.read_text(encoding='utf-8'))
    for key in keys:
        if not os.getenv(key):
            os.environ[key]=selected[key]
    print('Token lokal untuk Swagger tersimpan di .cache/final-local-secrets.json.',flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--port',type=int,default=8003)
    args=parser.parse_args()
    os.chdir(root)
    artifact=os.environ.setdefault('FISCYCLE_V3_ARTIFACTS','artifacts/v3.0.0-shadow')
    try:
        if args.check:
            load(artifact)
            load_trajectory(os.getenv('FISCYCLE_TRAJECTORY_ARTIFACTS'))
        else:
            folder = Path(artifact)
            freeze = json.loads((folder/'freeze.json').read_text(encoding='utf-8'))
            if sha(folder/'bundle.joblib') != freeze['sha256_bundle']:
                raise ValueError('artifact digest mismatch')
        load_policy(os.getenv('FISCYCLE_FINAL_POLICY'))
    except Exception as exc:
        raise SystemExit(f'Validasi bundle/policy gagal ({type(exc).__name__}). Periksa folder artifacts dan konfigurasi.') from exc
    print('Bundle model dan policy lolos validasi.',flush=True)
    if args.check:
        return
    local_tokens()
    os.environ.setdefault('FISCYCLE_V3_DB','.cache/water-final.sqlite3')
    os.environ.setdefault('FISCYCLE_V3_REPLAY_INGEST','1')
    import uvicorn
    if sys.platform == 'win32':
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    print(f'API lokal: http://127.0.0.1:{args.port}/docs | Ctrl+C untuk berhenti.',flush=True)
    try:
        uvicorn.run('app.water_v3.api:app',host='127.0.0.1',port=args.port,workers=1,proxy_headers=False)
    except KeyboardInterrupt:
        print('AI service berhenti.',flush=True)


if __name__=='__main__':
    main()
