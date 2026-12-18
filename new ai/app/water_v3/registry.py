"""Local operator registry. Serving traffic cannot promote artifacts."""
import json
from pathlib import Path

from .model import load
from .storage import encode,utc


def register(store,folder,bootstrap=False):
    folder=Path(folder).resolve()
    bundle,record=load(folder)
    if not bundle['version'].startswith('water-v3.'):
        raise ValueError('V3 registry requires a V3 bundle')
    digest=record['sha256_bundle']
    with store.connect(write=True) as db:
        current=db.execute("SELECT * FROM model_registry WHERE role='champion'").fetchone()
        role='champion' if bootstrap and current is None else 'challenger'
        db.execute('INSERT OR IGNORE INTO model_registry VALUES(?,?,?,?,?,?)',
                   (digest,bundle['version'],str(folder),utc(),encode(record),role))
        if bootstrap and current is None:
            db.execute("UPDATE model_registry SET role='champion' WHERE digest=?",(digest,))
        elif bootstrap and current and (current['digest'] != digest or Path(current['artifact_location']) != folder):
            bundle,record=load(current['artifact_location'])
            if current['digest']!=record['sha256_bundle']:
                raise ValueError('registered champion digest mismatch')
    return bundle,record


def switch(store,digest,reviewer,report=None,rollback=False):
    if not reviewer.strip():
        raise ValueError('A named reviewer is required')
    with store.connect(write=True) as db:
        row=db.execute('SELECT * FROM model_registry WHERE digest=?',(digest,)).fetchone()
        champion=db.execute("SELECT digest FROM model_registry WHERE role='champion'").fetchone()
        if not row or not champion or row['role']!=('retired' if rollback else 'challenger'):
            raise ValueError('Invalid registry transition')
        _,record=load(row['artifact_location'])
        if record['sha256_bundle']!=digest:
            raise ValueError('registered digest no longer matches')
        proof={'reason':'restore previously deployed champion'} if rollback else json.loads(Path(report).read_text(encoding='utf-8'))
        if not rollback:
            decision=proof.get('promotion_evidence',{})
            checks=('api_compatible','uncertainty_reviewed','risk_calibration_reviewed','integration_tests_passed')
            gain=proof.get('macro_skill_gain_vs_champion_pct')
            if (proof.get('scope')!='PROSPECTIVE_SAME_POND' or proof.get('challenger_sha')!=digest
                    or proof.get('champion_sha')!=champion['digest'] or proof.get('targets_comparable')!=12
                    or not isinstance(gain,(int,float)) or not gain>0
                    or not all(decision.get(key) is True for key in checks)
                    or decision.get('reviewer')!=reviewer or decision.get('approve_shadow') is not True):
                raise ValueError('Prospective evidence, quality gates and explicit shadow approval required')
        db.execute("UPDATE model_registry SET role='retired' WHERE role='champion'")
        db.execute("UPDATE model_registry SET role='champion' WHERE digest=?",(digest,))
        db.execute('INSERT INTO model_actions(at,action,digest,reviewer,evidence) VALUES(?,?,?,?,?)',
                   (utc(),'rollback' if rollback else 'promote_shadow',digest,reviewer,encode(proof)))
