"""Authenticated callback, worker, historical replay and model monitoring."""
import asyncio
from collections import defaultdict,deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hmac
import json
import logging
import os
import sqlite3
from time import monotonic
from typing import Annotated, Literal

import numpy as np
import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from starlette.datastructures import Headers

from app.water_v2.api import InferenceRequest, Reading
from app.water_v2.data import PARAMETERS, HORIZONS
from .adapters import HttpCursorSource
from .engine import Engine
from .model import UNITS
from .release import RELEASE, fallback_bundle, grouped_view, infer, load_policy, public_view
from .registry import register
from .storage import Conflict,Storage,utc
from .trajectory import GRID, VERSION as TRAJECTORY_VERSION, load_trajectory

logger=logging.getLogger(__name__)
bearer=HTTPBearer(auto_error=False)
Id = Annotated[str,Field(min_length=1,max_length=120,pattern=r'^[A-Za-z0-9._:-]+$')]


class SensorNotice(BaseModel):
    model_config=ConfigDict(extra='forbid')
    pool_id: Id
    sensor_record_id: Id
    reading: Reading
    lane: Literal['live','replay']='live'


class FlatNotice(BaseModel):
    """Backend shorthand for a single reading with no device diagnostics."""
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    pool_id: Id
    sensor_record_id: Id | None=None
    observed_at: AwareDatetime
    ph: float | None=None
    temperature: float | None=None
    turbidity: float | None=None
    tds: float | None=None
    lane: Literal['live','replay']='live'

    def nested(self):
        identity=self.sensor_record_id or 'time:'+utc(self.observed_at).replace('+','')
        return SensorNotice(pool_id=self.pool_id,sensor_record_id=identity,lane=self.lane,
                            reading=Reading(created_at=self.observed_at,**{p:getattr(self,p) for p in PARAMETERS}))


class V3InferenceRequest(InferenceRequest):
    mode: Literal['realtime','historical_replay','shadow','operational']

    @model_validator(mode='after')
    def service_clock(self):
        if self.mode!='historical_replay' and self.as_of is not None:
            raise ValueError('Only replay accepts a caller-specified inference time')
        return self


@dataclass
class Settings:
    database: str
    artifacts: str
    backend_token: str | None
    research_token: str | None
    ponds: frozenset
    worker_seconds: float
    replay: bool
    source_url: str | None
    source_token: str | None
    rate_per_minute: int=600
    drift_iqr_multiple: float=2.

    @classmethod
    def env(cls):
        data=cls(os.getenv('FISCYCLE_V3_DB','.cache/water-v3.sqlite3'),
                 os.getenv('FISCYCLE_V3_ARTIFACTS','artifacts/v3.0.0-shadow'),
                 os.getenv('FISCYCLE_V3_INGEST_TOKEN'),os.getenv('FISCYCLE_V3_RESEARCH_TOKEN'),
                 frozenset(x.strip() for x in os.getenv('FISCYCLE_V3_ALLOWED_POOLS','catfish_control').split(',') if x.strip()),
                 float(os.getenv('FISCYCLE_V3_WORKER_SECONDS','1')),os.getenv('FISCYCLE_V3_REPLAY_INGEST')=='1',
                 os.getenv('FISCYCLE_V3_SENSOR_FEED_URL'),os.getenv('FISCYCLE_V3_SENSOR_FEED_TOKEN'),
                 int(os.getenv('FISCYCLE_V3_RATE_LIMIT','600')),float(os.getenv('FISCYCLE_V3_DRIFT_IQR_MULTIPLE','2')))
        if (not data.ponds or not 0.1<=data.worker_seconds<=60 or data.rate_per_minute<1 or
                not 0<data.drift_iqr_multiple<=100 or
                data.backend_token and data.research_token and data.backend_token==data.research_token):
            raise ValueError('invalid role or worker configuration')
        return data


def enqueue(state,notice):
    if notice.pool_id not in state.settings.ponds:
        raise PermissionError('pond not allowed')
    return state.store.ingest(notice.lane,notice.pool_id,notice.sensor_record_id,notice.reading.model_dump(mode='json'))


def poll(state):
    if not state.feed:
        return
    with state.store.connect() as db:
        row=db.execute("SELECT cursor FROM source_cursor WHERE source='sensor_feed'").fetchone()
    cursor=row[0] if row else ''
    page=state.feed.fetch(cursor)
    for raw in page['items']:
        notice=SensorNotice.model_validate(raw)
        if notice.lane!='live':
            raise ValueError('poll adapter only accepts live records')
        enqueue(state,notice)
    with state.store.connect(write=True) as db:
        db.execute("INSERT INTO source_cursor VALUES('sensor_feed',?) ON CONFLICT(source) DO UPDATE SET cursor=excluded.cursor",(page['next_cursor'],))


async def worker(state):
    wait=state.settings.worker_seconds
    next_poll=0.
    while True:
        try:
            if state.feed and monotonic()>=next_poll:
                try:
                    await asyncio.to_thread(poll,state)
                    state.feed_state='connected'
                except Exception as exc:  # log the class only; connection errors can contain upstream secrets
                    state.feed_state='retrying'
                    logger.warning('Sensor feed unavailable (%s)',type(exc).__name__)
                next_poll=monotonic()+max(5.,wait)
            for _ in range(4):
                if not await asyncio.to_thread(state.engine.step):
                    break
            await asyncio.to_thread(state.engine.evaluate_due,'live',24)
            if state.settings.replay:
                await asyncio.to_thread(state.engine.evaluate_due,'replay',24)
            state.worker_state='running'
            wait=state.settings.worker_seconds
        except Exception as exc:
            state.worker_state='retrying'
            logger.warning('Worker retry after %s',type(exc).__name__)
            wait=min(60,wait*2)
        await asyncio.sleep(wait)


@asynccontextmanager
async def lifespan(application):
    settings=Settings.env()
    s=application.state
    s.settings=settings
    s.store=Storage(settings.database)
    s.final_policy=load_policy(os.getenv('FISCYCLE_FINAL_POLICY'))
    try:
        bundle,manifest=register(s.store,settings.artifacts,bootstrap=True)
        s.artifact_status='VERIFIED'
    except (OSError,ValueError,KeyError,TypeError,ImportError,EOFError) as exc:
        logger.warning('Using rules-only fallback (%s)',type(exc).__name__)
        bundle,manifest=fallback_bundle(s.final_policy),{'sha256_bundle':'UNAVAILABLE'}
        s.artifact_status='UNAVAILABLE_RULES_ONLY'
    trajectory=None
    s.trajectory_manifest=None
    try:
        candidate,proof=load_trajectory(os.getenv('FISCYCLE_TRAJECTORY_ARTIFACTS'))
        if proof['anchor_bundle_sha256']!=manifest['sha256_bundle']:
            raise ValueError('Trajectory was validated against a different anchor bundle')
        trajectory,s.trajectory_manifest=candidate,proof
    except (OSError,ValueError,KeyError,TypeError,ImportError,EOFError) as exc:
        logger.warning('Using trajectory persistence fallback (%s)',type(exc).__name__)
    s.engine=Engine(s.store,bundle,manifest,s.final_policy,trajectory)
    s.rate=defaultdict(deque)
    s.feed=HttpCursorSource(settings.source_url,settings.source_token) if settings.source_url else None
    s.feed_state='configured' if s.feed else 'callback_only'
    s.worker_state='starting'
    task=asyncio.create_task(worker(s))
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app=FastAPI(title='Fiscycle AI | Explainable Predictive Water Quality Intelligence',version=RELEASE,lifespan=lifespan)


class BoundBody:
    def __init__(self,app):
        self.app=app

    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or scope['method']!='POST':
            return await self.app(scope,receive,send)
        # Authenticate before reading a large payload and also bound chunked request data.
        headers=Headers(scope=scope)
        supplied=headers.get('authorization','').encode()
        settings=scope['app'].state.settings
        tokens=(settings.backend_token,settings.research_token)
        if not any(t and hmac.compare_digest(supplied,('Bearer '+t).encode()) for t in tokens):
            return await JSONResponse({'detail':'Bearer token required'},401)(scope,receive,send)
        declared=headers.get('content-length')
        if declared is not None and (not declared.isdigit() or len(declared)>9 or int(declared)>2_000_000):
            return await JSONResponse({'detail':'Request exceeds ingress limit'},413)(scope,receive,send)
        size=0
        chunks=[]
        while True:
            message=await receive()
            if message['type']=='http.disconnect':
                return
            chunk=message.get('body',b'')
            size+=len(chunk)
            if size>2_000_000:
                return await JSONResponse({'detail':'Request exceeds ingress limit'},413)(scope,receive,send)
            chunks.append(chunk)
            if not message.get('more_body',False):
                break
        pending=True
        async def bounded_receive():
            nonlocal pending
            if pending:
                pending=False
                return {'type':'http.request','body':b''.join(chunks),'more_body':False}
            return await receive()
        return await self.app(scope,bounded_receive,send)


app.add_middleware(BoundBody)


async def role(request:Request,auth:HTTPAuthorizationCredentials|None=Depends(bearer)):
    if auth is None:
        raise HTTPException(401,'Bearer token required')
    s=request.app.state
    allowed=[('ingest',s.settings.backend_token),('research',s.settings.research_token)]
    for name,token in allowed:
        if token and hmac.compare_digest(auth.credentials.encode(),token.encode()):
            bucket=s.rate[name]
            now=monotonic()
            while bucket and now-bucket[0]>=60:
                bucket.popleft()
            if len(bucket)>=s.settings.rate_per_minute:
                raise HTTPException(429,'Rate limit exceeded',headers={'Retry-After':'1'})
            bucket.append(now)
            return name
    raise HTTPException(401,'Invalid credential')


def pond_check(request,pool_id):
    if pool_id not in request.app.state.settings.ponds:
        raise HTTPException(403,'Pond not authorized')


def lane_check(request,lane,access):
    if lane=='replay' and (access!='research' or not request.app.state.settings.replay):
        raise HTTPException(403,'Replay access disabled')


@app.exception_handler(sqlite3.Error)
def db_unavailable(request,exc):
    logger.warning('Database request failed (%s)',type(exc).__name__)
    return JSONResponse({'detail':'Prediction storage temporarily unavailable'},503)


@app.get('/health')
def health(request:Request):
    s=request.app.state
    with s.store.connect() as db:
        db.execute('SELECT 1').fetchone()
    service=s.worker_state=='running'
    ok=service and s.artifact_status=='VERIFIED'
    return JSONResponse({'ready':ok,'service_available':service,'version':s.engine.bundle['version'],'release':RELEASE,
                         'artifact_status':s.artifact_status,'worker':s.worker_state,'database':'available',
                         'feed':s.feed_state,'operational_risk_enabled':False,
                         'trajectory_artifact_status':'VERIFIED' if s.trajectory_manifest else 'PERSISTENCE_FALLBACK'},200 if ok else 503)


@app.get('/models/status')
def models(request:Request,access:str=Depends(role)):
    s=request.app.state
    b=s.engine.bundle
    valid_pools=sorted(pool for pool in s.settings.ponds if s.final_policy['pond_thresholds'].get(pool))
    return {'version':b['version'],'release':RELEASE,'units':UNITS,'anomaly':{'readiness':'experimental' if b['anomaly'] else 'baseline_only','persistent_episodes':True},
            'forecast':[{k:s[k] for k in ('parameter','horizon','algorithm','readiness')} for s in b['forecasts'].values()],
            'trajectory':{'version':TRAJECTORY_VERSION,'lead_minutes':GRID,'targets':len(GRID)*len(PARAMETERS),
                          'sha256_bundle':s.trajectory_manifest['sha256_bundle'] if s.trajectory_manifest else None,
                          'anchor_bundle_sha256':s.engine.manifest.get('sha256_bundle'),
                          'trained_pond':s.engine.trajectory['pond_id'] if s.engine.trajectory else None},
            'threshold_policy_version':s.final_policy['identifier'],
            'risk':[{'parameter':p,'horizon':h,'readiness':'experimental' if any(p=='overall' or p in s.final_policy['pond_thresholds'][pool]
                     for pool in valid_pools) else 'unavailable','trained_classifier':bool(b['risk'].get(f'{p}:{h}',{}).get('model')),
                     'method':'max_parameter_heuristic' if p=='overall' else 'forecast_trend_proximity',
                     'operational_probability':False,'threshold_policy_version':s.final_policy['identifier']}
                    for p in (*PARAMETERS,'overall') for h in HORIZONS]}


def direct(payload,request,access,key=None,view='legacy'):
    pond_check(request,payload.pool_id)
    s=request.app.state
    now=pd.Timestamp(payload.as_of) if payload.mode=='historical_replay' else pd.Timestamp.now(tz='UTC')
    if payload.mode=='historical_replay' and access!='research':
        raise HTTPException(403,'Research role required')
    mode=payload.mode if payload.mode!='realtime' else 'shadow'
    try:
        body=infer([r.model_dump(mode='json') for r in payload.readings],payload.pool_id,now,now,mode,
                   s.engine.bundle,access=='research',s.final_policy,s.engine.trajectory)
    except ValueError as exc:
        raise HTTPException(422,'Invalid history') from exc
    body['anomaly']['event_state']='PERSISTED_ONLY_VIA_INGESTION'
    if mode=='operational':
        body['warnings'].append('OPERATIONAL_RISK_NOT_AUTHORIZED')
    if key:
        for name in ({'risk','anomaly','forecast'}-{key}):
            body.pop(name)
        if key!='forecast':
            body.pop('forecast_trajectory')
    body=body if access=='research' else public_view(body,s.final_policy)
    return grouped_view(body) if view=='grouped' else body


@app.post('/predict/all')
def all_models(payload:V3InferenceRequest,request:Request,view:Literal['legacy','grouped']='legacy',access:str=Depends(role)):
    return direct(payload,request,access,view=view)


@app.post('/predict/anomaly')
def anomaly(payload:V3InferenceRequest,request:Request,access:str=Depends(role)):
    return direct(payload,request,access,'anomaly')


@app.post('/predict/forecast')
def forecast(payload:V3InferenceRequest,request:Request,access:str=Depends(role)):
    return direct(payload,request,access,'forecast')


@app.post('/predict/risk')
def risk(payload:V3InferenceRequest,request:Request,access:str=Depends(role)):
    return direct(payload,request,access,'risk')


@app.post('/ingest/sensor',status_code=202)
def ingest(payload:SensorNotice|FlatNotice,request:Request,access:str=Depends(role)):
    if isinstance(payload,FlatNotice):
        payload=payload.nested()
    pond_check(request,payload.pool_id)
    lane_check(request,payload.lane,access)
    if payload.lane=='live' and access!='ingest':
        raise HTTPException(403,'Ingestion role required')
    try:
        return enqueue(request.app.state,payload)
    except Conflict as exc:
        raise HTTPException(409,str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422,'Timestamp or sensor record invalid') from exc


def query_history(request,pool_id,lane,access,limit):
    pond_check(request,pool_id)
    lane_check(request,lane,access)
    with request.app.state.store.connect() as db:
        rows=[json.loads(r[0]) for r in db.execute('''SELECT p.payload FROM observations o JOIN predictions p ON o.seq=p.seq
                    WHERE lane=? AND pond=? ORDER BY o.observed DESC LIMIT ?''',(lane,pool_id,limit))]
    return rows if access=='research' else [public_view(r,request.app.state.final_policy) for r in rows]


@app.get('/predictions/latest/{pool_id}')
def latest(pool_id:str,request:Request,lane:Literal['live','replay']='live',access:str=Depends(role)):
    result=query_history(request,pool_id,lane,access,1)
    if not result:
        raise HTTPException(404,'No prediction for this pond and stream')
    result=result[0]
    if lane=='live':
        now=pd.Timestamp.now(tz='UTC')
        age=(now-pd.Timestamp(result.get('observed_at',result['prediction_at_utc']))).total_seconds()
        stale_after=request.app.state.engine.bundle['policy']['stale_seconds']
        result['delivery_freshness']={'age_seconds':max(0.,age),'stale_after_seconds':stale_after,
                                      'status':'STALE' if age>stale_after else 'CURRENT'}
    return result


@app.get('/predictions/history/{pool_id}')
def history(pool_id:str,request:Request,lane:Literal['live','replay']='live',limit:int=Query(30,ge=1,le=100),access:str=Depends(role)):
    return {'items':query_history(request,pool_id,lane,access,limit)}


@app.get('/events/anomalies/{pool_id}')
def events(pool_id:str,request:Request,lane:Literal['live','replay']='live',limit:int=Query(30,ge=1,le=100),access:str=Depends(role)):
    pond_check(request,pool_id)
    lane_check(request,lane,access)
    with request.app.state.store.connect() as db:
        return {'items':[dict(x) for x in db.execute('SELECT * FROM anomaly_events WHERE lane=? AND pond=? AND confirmed_at IS NOT NULL ORDER BY started DESC LIMIT ?',
                                                    (lane,pool_id,limit))]}


@app.get('/monitoring/performance')
def performance(pool_id:str,request:Request,lane:Literal['live','replay']='live',days:int=Query(7,ge=1,le=30),access:str=Depends(role)):
    pond_check(request,pool_id)
    lane_check(request,lane,access)
    if days not in (1,7,30):
        raise HTTPException(422,'Choose 1, 7, or 30 days')
    result=request.app.state.engine.performance(pool_id,lane,days)
    if access!='research':
        result.pop('risk',None)
    return result


@app.get('/monitoring/drift')
def drift(pool_id:str,request:Request,lane:Literal['live','replay']='live',access:str=Depends(role)):
    pond_check(request,pool_id)
    lane_check(request,lane,access)
    state=request.app.state
    with state.store.connect() as db:
        latest=db.execute('SELECT MAX(observed) FROM observations WHERE lane=? AND pond=?',(lane,pool_id)).fetchone()[0]
        at=pd.Timestamp(latest) if latest and lane=='replay' else pd.Timestamp.now(tz='UTC')
        start=utc(at-pd.Timedelta(days=8))
        rows=state.store.history(db,lane,pool_id,start,utc(at),utc(at))
        modeled=[dict(row) for row in db.execute('''SELECT o.observed,t.domain,t.parameter,t.horizon,t.value
                 FROM prediction_targets t JOIN predictions p ON p.seq=t.seq JOIN observations o ON o.seq=t.seq
                 WHERE o.lane=? AND o.pond=? AND o.observed>=? AND p.version=?
                 AND (t.domain='forecast' OR ?='research')''',(lane,pool_id,start,state.engine.bundle['version'],access))]
    cutoff=at-pd.Timedelta(days=1)
    def summarize(blocks):
        old,recent=([v for v in b if v is not None] for b in blocks)
        enough=min(len(old),len(recent))>=30
        spread=float(np.quantile(old,.75)-np.quantile(old,.25)) if enough else None
        shift=float(np.median(recent)-np.median(old)) if enough else None
        ratio=abs(shift)/spread if spread else None
        return {'reference_n':len(old),'recent_n':len(recent),'median_shift':shift,
                'recent_missing_fraction':1-len(recent)/len(blocks[1]) if blocks[1] else None,'normalized_shift':ratio,
                'status':'INSUFFICIENT_REFERENCE' if ratio is None else 'REVIEW' if ratio>=state.settings.drift_iqr_multiple else 'WITHIN_REVIEW_LIMIT'}
    result=[]
    for p in PARAMETERS:
        blocks=[[r[p] for r in rows if (pd.Timestamp(r['created_at'])>=cutoff)==new] for new in (False,True)]
        result.append({'parameter':p,**summarize(blocks)})
    grouped=defaultdict(lambda:[[],[]])
    for row in modeled:
        grouped[row['domain'],row['parameter'],row['horizon']][int(pd.Timestamp(row['observed'])>=cutoff)].append(row['value'])
    prediction_drift=[{'domain':d,'parameter':p,'horizon':h,**summarize(blocks)} for (d,p,h),blocks in sorted(grouped.items())]
    return {'reference':'PREVIOUS_SEVEN_DAYS','recent':'LAST_24_HOURS','stale':latest is None or (at-pd.Timestamp(latest)).total_seconds()>600,
            'drift_is_performance_degradation':False,'parameters':result,'prediction_distributions':prediction_drift}


@app.get('/models/versions')
def versions(request:Request,access:str=Depends(role)):
    with request.app.state.store.connect() as db:
        return {'items':[dict(x) for x in db.execute('SELECT digest,version,registered_at,role FROM model_registry ORDER BY registered_at DESC')]}


@app.get('/retraining/status')
def retraining_status(request:Request,access:str=Depends(role)):
    return {'schedule':'OPERATOR_CONFIGURED','policy':'OFFLINE_CHALLENGER_REVIEW','automatic_promotion':False}
