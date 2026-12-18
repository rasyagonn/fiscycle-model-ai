"""Durable single-node serving ledger with transactional idempotency."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

import pandas as pd


def utc(value=None):
    stamp = pd.Timestamp(value if value is not None else datetime.now(timezone.utc)).tz_convert('UTC')
    return stamp.isoformat(timespec='microseconds')


def encode(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


class Conflict(Exception):
    """An immutable sensor ID/timestamp has a different payload."""


class Storage:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            # Rollback journaling works with the SQLite versions bundled by the supported Python runtimes.
            db.execute('PRAGMA journal_mode=DELETE')
            db.executescript(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))

    @contextmanager
    def connect(self,write=False):
        db=sqlite3.connect(self.path,timeout=15,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=FULL')
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def ingest(self,lane,pond,source_id,reading):
        reading={**reading,'created_at':utc(reading['created_at'])}
        observed=reading['created_at']
        received=observed if lane=='replay' else utc()
        if observed>received:
            raise ValueError('future observation')
        canonical=encode(reading)
        with self.connect(write=True) as db:
            matches=db.execute('SELECT * FROM observations WHERE lane=? AND pond=? AND (source_id=? OR observed=?)',
                               (lane,pond,source_id,observed)).fetchall()
            if matches:
                if len(matches)!=1 or matches[0]['reading']!=canonical:
                    raise Conflict('sensor identity or observation timestamp conflict')
                return {'sequence':matches[0]['seq'],'state':matches[0]['state'],'duplicate':True}
            latest=db.execute('SELECT MAX(observed) FROM observations WHERE lane=? AND pond=? AND state IN (\'pending\',\'done\')',(lane,pond)).fetchone()[0]
            state='late' if latest and observed<latest else 'pending'
            res=db.execute('INSERT INTO observations(lane,pond,source_id,observed,received,reading,state) VALUES (?,?,?,?,?,?,?)',
                           (lane,pond,source_id,observed,received,canonical,state))
            return {'sequence':res.lastrowid,'state':state,'duplicate':False}

    @staticmethod
    def history(db,lane,pond,start,end,available):
        return [json.loads(r[0]) for r in db.execute('''SELECT reading FROM observations
            WHERE lane=? AND pond=? AND observed BETWEEN ? AND ? AND received<=? ORDER BY observed''',
            (lane,pond,start,end,available))]

    def apply_events(self,db,observation,payload,bundle):
        lane,pond,now=observation['lane'],observation['pond'],observation['observed']
        settings=bundle['optimized_policy']['anomaly_events']
        flag=payload['anomaly']
        stale=flag.get('legacy_status',flag['status'])=='STALE'
        current={(p,k) for p,rs in flag['reason_codes'].items() for k in rs} if not stale else set()
        candidates=[]
        last=db.execute('''SELECT MAX(o.observed) FROM observations o JOIN predictions p ON p.seq=o.seq
                           WHERE o.lane=? AND o.pond=?''',(lane,pond)).fetchone()[0]
        if last and (pd.Timestamp(now)-pd.Timestamp(last)).total_seconds()>bundle['policy']['gap_seconds']:
            db.execute('''UPDATE anomaly_events SET ended=?,status='interrupted' WHERE lane=? AND pond=? AND ended IS NULL''',(last,lane,pond))
        existing={(r['parameter'],r['reason']):r for r in db.execute('SELECT * FROM anomaly_events WHERE lane=? AND pond=? AND ended IS NULL',(lane,pond))}
        # Stale rows are missing evidence, not recoveries.
        eligible=set(existing)|current if not stale else set()
        for key in eligible:
            p,k=key
            row=existing.get(key)
            active=key in current
            if not active:
                if not row['confirmed_at'] or row['clears']+1>=settings['recover_readings']:
                    db.execute('UPDATE anomaly_events SET ended=?,status=? WHERE event_id=?',
                               (now,'recovered' if row['confirmed_at'] else 'unconfirmed',row['event_id']))
                else:
                    db.execute('UPDATE anomaly_events SET clears=clears+1 WHERE event_id=?',(row['event_id'],))
                continue
            identity = row['event_id'] if row else hashlib.sha256(encode([lane,pond,p,k,now,bundle['version']]).encode()).hexdigest()[:24]
            if not row:
                db.execute('''INSERT INTO anomaly_events(event_id,lane,pond,parameter,reason,started,latest_detection,status,severity,version,score,streak)
                              VALUES(?,?,?,?,?,?,?,'pending','review',?,?,0)''',(identity,lane,pond,p,k,now,now,bundle['version'],flag['score']))
            seen=(row['streak'] if row else 0)+1
            start=row['started'] if row else now
            confirmed=row['confirmed_at'] if row else None
            notified=row['notified_at'] if row else None
            critical=k=='operational_violation' and p in bundle['optimized_policy']['operational_thresholds']
            if not confirmed and seen>=(1 if critical else settings['confirm_readings']):
                confirmed=now
                cooldown=db.execute('SELECT MAX(notified_at) FROM anomaly_events WHERE lane=? AND pond=? AND parameter=? AND reason=?',
                                    (lane,pond,p,k)).fetchone()[0]
                if critical or not cooldown or (pd.Timestamp(now)-pd.Timestamp(cooldown)).total_seconds()>=60*settings['cooldown_minutes']:
                    notified=now
                    candidates.append(identity)
            severity='high' if critical else 'elevated_review' if confirmed and (pd.Timestamp(now)-pd.Timestamp(start)).total_seconds()>=60*settings['escalate_minutes'] else 'review'
            db.execute('''UPDATE anomaly_events SET latest_detection=?,streak=?,clears=0,status=?,confirmed_at=?,
                          notified_at=?,severity=?,score=? WHERE event_id=?''',
                       (now,seen,'confirmed' if confirmed else 'pending',confirmed,notified,severity,flag['score'],identity))
        flag['active_events']=[dict(r) for r in db.execute('''SELECT * FROM anomaly_events
                WHERE lane=? AND pond=? AND confirmed_at IS NOT NULL AND ended IS NULL ORDER BY started,event_id''',(lane,pond))]
        flag['candidate_notification_ids']=sorted(candidates)
        flag['event_id']=flag['active_events'][0]['event_id'] if flag['active_events'] else None
        flag['notification_delivery']='REVIEW_CANDIDATES_ONLY'
