"""Build the allowlisted and versioned Fiscycle AI handover ZIP."""
from pathlib import Path
import hashlib
import json
import zipfile


def main():
    root=Path(__file__).resolve().parents[1]
    out=root/'FISCYCLE_AI_FINAL.zip'
    report=root/'reports/final-release'
    assert json.loads((report/'http_verification.json').read_text())['status']=='PASS'
    assert json.loads((report/'test_verification.json').read_text())['status']=='PASS'
    files={n:n for n in ('START_FISCYCLE_AI.cmd','requirements.txt','requirements-test.txt','requirements-research.txt',
                          '.dockerignore','examples/replay_sample.csv','docs/BACKEND_FINAL.md')}
    files.update({'README.md':'README_FINAL.md','Dockerfile':'Dockerfile.v3','env.example':'env.v3.example'})
    for base,extensions in [('app',{'.py','.json','.sql'}),('tests',{'.py'})]:
        for path in (root/base).rglob('*'):
            if path.is_file() and path.suffix in extensions and '__pycache__' not in path.parts:
                rel=path.relative_to(root).as_posix()
                files[rel]=rel
    for name in ('launch_final.py','verify_final_http.py','manage_water_v3.py','train_water_v3.py',
                 'optimize_water_v21.py','water_v2_experiment.py','replay_water_v3.py'):
        files[f'tools/{name}']=f'tools/{name}'
    for name in ('bundle.joblib','freeze.json','threshold_registry.json'):
        rel=f'artifacts/v3.0.0-shadow/{name}'
        files[rel]=rel
    for name in ('http_verification.json','archive_http_verification.json','test_verification.json','FUNCTIONAL_MATRIX.md','openapi.json','predict_all_actual.json',
                 'predict_all_request.json','replay_performance.json','risk_excursions_actual.json','RELEASE_REPORT.md'):
        rel=f'reports/final-release/{name}'
        files[rel]=rel
    bundle='artifacts/v3.0.0-shadow/bundle.joblib'
    frozen=json.loads((root/'artifacts/v3.0.0-shadow/freeze.json').read_text())
    manifest={k:hashlib.sha256((root/v).read_bytes()).hexdigest() for k,v in sorted(files.items())}
    assert manifest[bundle]==frozen['sha256_bundle']
    scratch=out.with_suffix('.zip.tmp')
    with zipfile.ZipFile(scratch,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for dest,source in sorted(files.items()):
            z.write(root/source,dest)
        z.writestr('RELEASE_MANIFEST.json',json.dumps({'version':'3.0.0-final','sha256':manifest},indent=2)+'\n')
    with zipfile.ZipFile(scratch) as z:
        assert z.testzip() is None
        assert all(hashlib.sha256(z.read(name)).hexdigest()==checksum for name,checksum in manifest.items())
    scratch.replace(out)
    print(f'{out} ({out.stat().st_size:,} bytes, {len(files)+1} files)')
    print('SHA-256',hashlib.sha256(out.read_bytes()).hexdigest())


if __name__=='__main__':
    main()
