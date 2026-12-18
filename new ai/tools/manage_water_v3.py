"""Offline registry and retraining assessment. Run on a trusted operator machine."""
import argparse
import json
import os
from pathlib import Path
import sys

import joblib
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.water_v3.engine import Engine
from app.water_v3.model import load
from app.water_v3.registry import register,switch
from app.water_v3.storage import Storage,utc
from train_water_v3 import benchmark
from water_v2_experiment import source_data,write_json


def compare(args):
    champion,c0=load(args.champion)
    challenger,c1=load(args.challenger)
    raw=source_data(args.csv)
    end=max(pd.Timestamp(c0['sensor_window_end']),pd.Timestamp(c1['sensor_window_end']))
    if raw.empty or raw.created_at.min()<=end or set(raw.pool_id)!={champion['pond_id']} or champion['pond_id']!=challenger['pond_id']:
        raise ValueError('Prospective review needs subsequent observations from the same pond')
    args.out.mkdir(parents=True)
    benchmark(raw,challenger,champion,args.out,'PROSPECTIVE_SAME_POND')
    f=pd.read_csv(args.out/'forecast_benchmark.csv').query("portion == 'all' and n >= 100")
    previous=f.previous_skill_pct
    new=f.skill_pct
    comparable=int((previous.notna() & new.notna()).sum())
    write_json(args.out/'promotion_review.json',{'scope':'PROSPECTIVE_SAME_POND','challenger_sha':c1['sha256_bundle'],
               'champion_sha':c0['sha256_bundle'],'targets_comparable':comparable,'source_sha256':__import__('hashlib').sha256(args.csv.read_bytes()).hexdigest(),
               'macro_skill_gain_vs_champion_pct':float((new-previous).mean()) if comparable else None,
               'promotion_evidence':{'api_compatible':False,'uncertainty_reviewed':False,'risk_calibration_reviewed':False,
                                     'integration_tests_passed':False,'reviewer':None,'approve_shadow':False}})


def assess(args,store):
    b,f=load(args.artifacts)
    pond=b['pond_id']
    cutoff=f['sensor_window_end']
    with store.connect() as db:
        rows=db.execute('''SELECT COUNT(*) FROM observations WHERE lane='live' AND pond=? AND observed>? AND state='done' ''',
                        (pond,utc(cutoff))).fetchone()[0]
        done=db.execute('''SELECT COUNT(*) FROM evaluations e JOIN observations o ON o.seq=e.seq WHERE o.lane='live'
                          AND o.pond=? AND observed>? AND status='evaluated' ''',(pond,utc(cutoff))).fetchone()[0]
    performance=Engine(store,b,f).performance(pond,'live',7)
    adverse=any(r['evaluated']>=args.min_evaluations and r.get('skill_pct') is not None and r['skill_pct']<args.min_skill
                for r in performance['forecast'])
    eligible=rows>=args.min_new and done>=args.min_evaluations
    print(json.dumps({'new_live_records':rows,'mature_evaluations':done,'eligible_for_review':eligible,
                      'negative_skill_trigger':adverse,'automatic_train':False,'automatic_promotion':False},indent=2))


def review_event(args,store):
    if not args.reviewer.strip():
        raise ValueError('Named reviewer required')
    with store.connect(write=True) as db:
        event=db.execute('SELECT event_id FROM anomaly_events WHERE event_id=?',(args.event,)).fetchone()
        if not event:
            raise ValueError('Unknown event')
        db.execute('INSERT INTO anomaly_reviews(event_id,reviewed_at,reviewer,outcome,note) VALUES(?,?,?,?,?)',
                   (args.event,utc(),args.reviewer,args.outcome,args.note))


def export_observations(args,store):
    cutoff=utc(args.after)
    with store.connect() as db:
        rows=[json.loads(r['reading'])|{'id':r['source_id'],'pool_id':r['pond']}
              for r in db.execute('''SELECT reading,source_id,pond FROM observations o WHERE lane='live'
                     AND pond=? AND observed>? AND state IN ('done','late')
                     AND received<=? ORDER BY observed''',(args.pond,cutoff,utc(args.until)))]
    if not rows:
        raise ValueError('No eligible live observations to export')
    data=pd.DataFrame(rows)
    data['created_at_wib']=pd.to_datetime(data.created_at,utc=True,format='mixed').dt.tz_convert('Asia/Jakarta').dt.tz_localize(None)
    with args.out.open('x',encoding='utf-8',newline='') as file:
        data.to_csv(file,index=False)
    print(f'{len(data)} live observations exported, source unchanged')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',default=os.getenv('FISCYCLE_V3_DB','.cache/water-v3.sqlite3'))
    sub=p.add_subparsers(dest='operation',required=True)
    a=sub.add_parser('register'); a.add_argument('artifacts',type=Path)
    a=sub.add_parser('promote'); a.add_argument('digest'); a.add_argument('--evidence',type=Path,required=True); a.add_argument('--reviewer',required=True)
    a=sub.add_parser('rollback'); a.add_argument('digest'); a.add_argument('--reviewer',required=True)
    a=sub.add_parser('assess'); a.add_argument('--artifacts',type=Path,default=Path('artifacts/v3.0.0-shadow')); a.add_argument('--min-new',type=int,default=1000); a.add_argument('--min-evaluations',type=int,default=100); a.add_argument('--min-skill',type=float,default=-5)
    a=sub.add_parser('compare'); a.add_argument('--champion',type=Path,required=True); a.add_argument('--challenger',type=Path,required=True); a.add_argument('--csv',type=Path,required=True); a.add_argument('--out',type=Path,required=True)
    a=sub.add_parser('review-event'); a.add_argument('event'); a.add_argument('--reviewer',required=True); a.add_argument('--outcome',choices=['confirmed','dismissed','inconclusive'],required=True); a.add_argument('--note',default='')
    a=sub.add_parser('export-live'); a.add_argument('--pond',required=True); a.add_argument('--after',required=True); a.add_argument('--until',required=True); a.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    if args.operation=='compare':
        compare(args)
        return
    store=Storage(args.db)
    if args.operation=='register':
        _,record=register(store,args.artifacts)
        print(record['sha256_bundle'])
    elif args.operation in ('promote','rollback'):
        switch(store,args.digest,args.reviewer,getattr(args,'evidence',None),rollback=args.operation=='rollback')
        print('Registry updated; restart service to load the selected shadow champion.')
    elif args.operation=='assess':
        assess(args,store)
    elif args.operation=='export-live':
        export_observations(args,store)
    else:
        review_event(args,store)


if __name__=='__main__':
    main()
