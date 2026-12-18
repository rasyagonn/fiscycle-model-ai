"""Build the 3.1.0 handover with an explicit runtime and evidence allowlist."""
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

VERSION='3.1.0'
ROOT=Path(__file__).resolve().parents[1]


def main():
    out=ROOT/f'FISCYCLE_AI_INTELLIGENCE_{VERSION}.zip'
    proof=json.loads((ROOT/'reports/intelligence/demo/http_verification.json').read_text(encoding='utf-8'))
    assert proof['status']=='PASS' and proof['trajectory_points']==160
    names={}
    flat=('START_FISCYCLE_AI.cmd','requirements.txt','requirements-test.txt','.dockerignore',
          'API_DOCUMENTATION.md','MODEL_EVALUATION.md','FINAL_RELEASE_REPORT.md','DEPLOYMENT_GUIDE.md','DEMO_GUIDE.md',
          'examples/replay_sample.csv','artifacts/freeze.json',
          'tools/launch_final.py','tools/verify_final_http.py','tools/verify_intelligence.py',
          'tools/train_trajectory.py','tools/evaluate_served_trajectory.py')
    names.update({n:n for n in flat})
    names.update({'README.md':'README_INTELLIGENCE.md','AUDIT_REPORT.md':'AUDIT_3_1.md',
                  'Dockerfile':'Dockerfile.v3','env.example':'env.v3.example'})
    for directory,suffixes in [('app',{'.py','.json','.sql'}),('tests',{'.py'}),('integration',{'.mjs'}),
                               ('reports/intelligence/forecast',{'.csv','.json'})]:
        for path in (ROOT/directory).rglob('*'):
            if path.is_file() and path.suffix in suffixes and '__pycache__' not in path.parts:
                key=path.relative_to(ROOT).as_posix()
                names[key]=key
    for version in ('v3.0.0-shadow','trajectory-v1'):
        prefix=f'artifacts/{version}'
        freeze=json.loads((ROOT/prefix/'freeze.json').read_text(encoding='utf-8'))
        for filename in ('bundle.joblib','freeze.json'):
            path=f'{prefix}/{filename}'
            names[path]=path
        assert hashlib.sha256((ROOT/prefix/'bundle.joblib').read_bytes()).hexdigest()==freeze['sha256_bundle']
    for name in ('HEALTH_MODELS.json','http_verification.json','replay_performance.json','predict_all_request.json',
                 'predict_all_actual.json','openapi.json','FUNCTIONAL_MATRIX.md','DEMO_FORECAST.png'):
        path=f'reports/intelligence/demo/{name}'
        names[path]=path
    for name in ('LEGACY_INCIDENT_REPRODUCTION.json','REGRESSION_TESTS.txt','ARCHIVE_VERIFICATION.json'):
        path=f'reports/intelligence/{name}'
        names[path]=path
    manifest={k:hashlib.sha256((ROOT/v).read_bytes()).hexdigest() for k,v in sorted(names.items())}
    tmp=out.with_suffix('.zip.tmp')
    with ZipFile(tmp,'w',compression=ZIP_DEFLATED,compresslevel=6) as archive:
        for dest,source in sorted(names.items()):
            archive.write(ROOT/source,dest)
        archive.writestr('RELEASE_MANIFEST.json',json.dumps({'version':VERSION,'sha256':manifest},indent=2)+'\n')
    with ZipFile(tmp) as archive:
        assert archive.testzip() is None
        assert all(hashlib.sha256(archive.read(key)).hexdigest()==digest for key,digest in manifest.items())
    tmp.replace(out)
    print(f'{out.name}, {len(manifest)+1} entries, {out.stat().st_size:,} bytes')
    print('SHA-256',hashlib.sha256(out.read_bytes()).hexdigest())


if __name__=='__main__':
    main()
