"""Process durable observations and mature predictions on a separate worker tick."""
import json
import logging
import sqlite3
import time

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from app.water_v2.data import PARAMETERS, prepare
from .release import infer,load_policy
from .risk import target
from .storage import encode,utc

log=logging.getLogger(__name__)


class Engine:
    def __init__(self,store,bundle,manifest,final_policy=None,trajectory=None):
        self.store,self.bundle,self.manifest=store,bundle,manifest
        self.final_policy=final_policy or load_policy()
        self.trajectory=trajectory

    def step(self):
        seq=None
        try:
            with self.store.connect(write=True) as db:
                obs=db.execute("SELECT * FROM observations WHERE state='pending' ORDER BY seq LIMIT 1").fetchone()
                if obs is None:
                    return False
                seq=obs['seq']
                observed=pd.Timestamp(obs['observed'])
                issued=observed if obs['lane']=='replay' else pd.Timestamp.now(tz='UTC')
                readings=self.store.history(db,obs['lane'],obs['pond'],utc(observed-pd.Timedelta(hours=25)),obs['observed'],utc(issued))
                mode='historical_replay' if obs['lane']=='replay' else 'shadow'
                started=time.perf_counter()
                payload=infer(readings,obs['pond'],observed,issued,mode,self.bundle,True,self.final_policy,self.trajectory)
                payload['sensor_record_id']=obs['source_id']
                self.store.apply_events(db,obs,payload,self.bundle)
                elapsed=(time.perf_counter()-started)*1000
                payload['inference_latency_ms']=round(elapsed,2)
                cfg=self.bundle['optimized_policy']
                snapshot={'base':self.bundle['policy'],'research_thresholds':self.final_policy['pond_thresholds'].get(obs['pond'],{}),
                          'risk_registry_version':self.final_policy['identifier'],'risk_feasibility':cfg['risk_feasibility'],
                          'methods':{f"{domain}:{r['parameter']}:{r['horizon_minutes']}":r['method']
                                     for domain in ('risk','forecast') for r in payload[domain]}}
                db.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,?)',
                           (seq,self.bundle['version'],self.manifest['sha256_bundle'],utc(issued),elapsed,encode(payload),encode(snapshot)))
                self.store_targets(db,seq,observed,payload,snapshot)
                db.execute("UPDATE observations SET state='done' WHERE seq=?",(seq,))
            return True
        except sqlite3.Error:
            # Roll back the transaction and keep the queue item for retry on infrastructure failure.
            log.exception('Database operation failed during inference')
            raise
        except (ValueError,KeyError,TypeError,RuntimeError,ArithmeticError):
            log.exception('Inference job failed for sequence=%s',seq)
            if seq is not None:
                with self.store.connect(write=True) as db:
                    db.execute("""UPDATE observations SET attempts=attempts+1,
                               state=CASE WHEN attempts>=2 THEN 'error' ELSE state END WHERE seq=? AND state='pending'""",(seq,))
            return False

    @staticmethod
    def store_targets(db,seq,observed,payload,snapshot):
        gap=snapshot['base']['gap_seconds']
        confirm=snapshot['base']['confirm_readings']
        for domain, field in [('forecast','predicted_value'),('risk','risk_score')]:
            for row in payload[domain]:
                v=row[field]
                if v is None:
                    continue
                if domain=='risk':
                    # The historical label describes a *new* onset. Ongoing and partial union indicators
                    # remain accessible even though they are not comparable to that outcome.
                    if row.get('prediction_scope')!='FUTURE_RESEARCH_EXCURSION_INDICATOR' or (
                            row['parameter']=='overall' and set(row.get('coverage',()))!=set(PARAMETERS)):
                        continue
                    v/=100
                h=row['horizon_minutes']
                at=observed+pd.Timedelta(minutes=h)
                grace=pd.Timedelta(seconds=gap*(confirm+1 if domain=='risk' else 1))
                interval=row.get('interval') or {}
                db.execute('INSERT INTO prediction_targets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                           (seq,domain,row['parameter'],h,utc(at),utc(at+grace),v,row.get('current_value'),
                            interval.get('lower'),interval.get('upper'),row.get('research_warning'),row.get('score_threshold')))

    def evaluate_due(self,lane='live',limit=64):
        count=0
        with self.store.connect(write=True) as db:
            rows=db.execute('''WITH watermark AS (
                           SELECT pond,MAX(observed) AS reached FROM observations WHERE lane=? GROUP BY pond)
                           SELECT t.*,o.lane,o.pond,o.observed,o.reading,p.snapshot,p.issued,w.reached
                           FROM prediction_targets t JOIN observations o ON t.seq=o.seq JOIN predictions p ON t.seq=p.seq
                           LEFT JOIN watermark w ON w.pond=o.pond
                           WHERE o.lane=? AND t.due_at<=CASE WHEN o.lane='replay' THEN w.reached ELSE ? END
                           AND NOT EXISTS (SELECT 1 FROM evaluations e WHERE e.seq=t.seq AND e.domain=t.domain
                           AND e.parameter=t.parameter AND e.horizon=t.horizon)
                           ORDER BY t.due_at LIMIT ?''',(lane,lane,utc(),limit)).fetchall()
            for r in rows:
                evaluated=r['reached'] if lane=='replay' else utc()
                self.evaluate_target(db,r,evaluated)
                count+=1
        return count

    def evaluate_target(self,db,r,evaluated_at):
        snapshot=json.loads(r['snapshot'])
        base=snapshot['base']
        start=pd.Timestamp(r['observed'])
        target_at=pd.Timestamp(r['target_at'])
        # Include a prior row to distinguish onset from a pre-existing episode at origin.
        earliest=start-pd.Timedelta(minutes=20) if r['domain']=='risk' else start
        end=pd.Timestamp(r['due_at']) if r['domain']=='risk' else target_at+pd.Timedelta(seconds=base['target_tolerance_seconds'])
        rows=self.store.history(db,r['lane'],r['pond'],utc(earliest),utc(end),evaluated_at)
        actual, actual_at = None,None
        if rows:
            clean=prepare(pd.DataFrame([{**a,'pool_id':r['pond']} for a in rows]),base)
            if start in clean.index:
                if r['domain']=='forecast':
                    tolerance=pd.Timedelta(seconds=base['target_tolerance_seconds'])
                    chosen=clean.index.get_indexer([target_at],method='nearest',tolerance=tolerance)[0]
                    if chosen>=0:
                        candidate=clean.index[chosen]
                        valid=clean.loc[start:candidate,r['parameter']].notna().all()
                        if valid and clean.segment.loc[start]==clean.segment.iloc[chosen]:
                            actual,actual_at=float(clean[r['parameter']].iloc[chosen]),utc(candidate)
                else:
                    y,onsets,_,_=target(clean,r['parameter'],r['horizon'],base,snapshot)
                    if pd.notna(y.loc[start]):
                        actual=int(y.loc[start])
                        if actual:
                            actual_at=utc(onsets.loc[start])
                            # Queue delay can place an onset after measurement but before publication.
                            # Such a record cannot demonstrate early warning at time of issue.
                            if actual_at<=r['issued']:
                                actual,actual_at=None,None
        error,baseline,covered,bias=None,None,None,None
        if actual is not None and r['domain']=='forecast':
            bias=r['value']-actual
            error=abs(bias)
            baseline=abs(r['baseline']-actual)
            covered=int(r['lower_interval']<=actual<=r['upper_interval']) if r['lower_interval'] is not None else None
        db.execute('INSERT INTO evaluations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (r['seq'],r['domain'],r['parameter'],r['horizon'],evaluated_at,actual_at,actual,
                    'evaluated' if actual is not None else 'unknown_coverage_or_quality',error,error**2 if error is not None else None,
                    baseline,covered,bias))

    def performance(self,pond,lane,window_days):
        with self.store.connect() as db:
            watermark=db.execute('SELECT MAX(observed) FROM observations WHERE lane=? AND pond=?',(lane,pond)).fetchone()[0]
            at=pd.Timestamp(watermark) if lane=='replay' and watermark else pd.Timestamp.now(tz='UTC')
            since=utc(at-pd.Timedelta(days=window_days))
            rows=[dict(r) for r in db.execute('''SELECT e.*,t.value,t.alert,p.version,p.issued,p.snapshot,o.observed
                   FROM evaluations e JOIN observations o ON o.seq=e.seq JOIN predictions p ON p.seq=e.seq
                   JOIN prediction_targets t ON t.seq=e.seq AND t.domain=e.domain AND t.horizon=e.horizon AND t.parameter=e.parameter
                   WHERE o.lane=? AND o.pond=? AND p.issued>=?''',(lane,pond,since))]
            obs=[dict(r) for r in db.execute('''SELECT o.state,p.duration_ms,p.payload FROM observations o
                 LEFT JOIN predictions p ON p.seq=o.seq WHERE lane=? AND pond=? AND observed>=?''',(lane,pond,since))]
            ev=dict(db.execute('''SELECT COUNT(*) AS events,COALESCE(SUM(notified_at IS NOT NULL),0) AS candidates,
                           COALESCE(SUM(status='recovered'),0) AS recovered FROM anomaly_events WHERE lane=? AND pond=?
                           AND started>=? AND confirmed_at IS NOT NULL''',(lane,pond,since)).fetchone())
        forecasts,risks=[],[]
        if rows:
            for row in rows:
                snapshot=json.loads(row.pop('snapshot'))
                row['method']=snapshot.get('methods',{}).get(f"{row['domain']}:{row['parameter']}:{row['horizon']}") or 'legacy_unclassified'
                row['policy_version']=snapshot.get('risk_registry_version','legacy_unclassified') if row['domain']=='risk' else 'not_applicable'
            data=pd.DataFrame(rows)
            for (domain,version,p,h,method,policy_version),part in data.groupby(['domain','version','parameter','horizon','method','policy_version']):
                known=part.loc[part.status.eq('evaluated')]
                m={'version':version,'parameter':p,'horizon':int(h),'evaluated':len(known),'unknown':len(part)-len(known),
                   'method':method,'policy_version':policy_version}
                if len(known) and domain=='forecast':
                    mae,base=known.absolute_error.mean(),known.baseline_error.mean()
                    m.update(mae=float(mae),rmse=float(np.sqrt(known.squared_error.mean())),bias=float(known.bias.mean()),
                             persistence_mae=float(base),skill_pct=float(100*(1-mae/base)) if base else None,
                             interval_coverage=float(known.covered.dropna().mean()) if known.covered.notna().any() else None)
                elif len(known) and domain=='risk':
                    alarms=known.alert.eq(1)
                    positive=known.actual.eq(1)
                    tp=int((alarms&positive).sum())
                    onsets=sorted(pd.to_datetime(known.loc[positive,'actual_at'].dropna().unique(),utc=True,format='mixed'))
                    cluster_of={}
                    clusters=0
                    for i,onset in enumerate(onsets):
                        if i==0 or onset-onsets[i-1]>pd.Timedelta(minutes=30):
                            clusters+=1
                        cluster_of[onset]=clusters
                    lead=(pd.to_datetime(known.loc[alarms&positive,'actual_at'],utc=True,format='mixed')-
                          pd.to_datetime(known.loc[alarms&positive,'issued'],utc=True,format='mixed')).dt.total_seconds()/60
                    alerted_onsets=pd.to_datetime(known.loc[alarms&positive,'actual_at'],utc=True,format='mixed')
                    lead_by_event=lead.groupby(alerted_onsets.map(cluster_of)).max()
                    # Deduplicate alerted-negative rows into time-separated runs in this group.
                    false_at=pd.to_datetime(known.loc[alarms&~positive,'observed'],utc=True,format='mixed').sort_values()
                    false_clusters=int((false_at.diff().gt(pd.Timedelta(minutes=10))|false_at.diff().isna()).sum())
                    days=pd.to_datetime(known.observed,utc=True,format='mixed').dt.tz_convert('Asia/Jakarta').dt.normalize().nunique()
                    m.update(score_pr_auc=float(average_precision_score(positive,known.value)) if positive.nunique()==2 else None,
                             precision=tp/alarms.sum() if alarms.any() else None,recall=tp/positive.sum() if positive.any() else None,
                             independent_onset_clusters=clusters,event_recall=len(lead_by_event)/clusters if clusters else None,
                             false_alert_clusters_per_observed_day=false_clusters/days if days else None,
                             lead_time_median_minutes=float(lead_by_event.median()) if len(lead_by_event) else None,brier=None,calibration='RESEARCH_SCORE_ONLY')
                (forecasts if domain=='forecast' else risks).append(m)
        quality={q:0 for q in ('VALID','PARTIAL','INVALID','STALE')}
        latencies=[]
        for row in obs:
            if row['payload']:
                status=json.loads(row['payload'])['data_quality']
                quality[status]=quality.get(status,0)+1
                latencies.append(row['duration_ms'])
        return {'lane':lane,'window_days':window_days,'forecast':forecasts,'risk':risks,'anomaly_events':ev,
                'operations':{'observations':len(obs),'failed':sum(r['state']=='error' for r in obs),
                              'late':sum(r['state']=='late' for r in obs),'completed':len(latencies),'data_quality':quality,
                              'latency_p95_ms':float(np.quantile(latencies,.95)) if latencies else None}}
