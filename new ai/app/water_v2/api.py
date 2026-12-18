"""Standalone V2 entrypoint using the existing AI Service environment."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
import joblib
import numpy as np
import pandas as pd
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .anomaly import score_anomaly
from .data import HORIZONS, PARAMETERS, engineer, prepare, read_policy
from . import optimization, runtime_v21

VERSION = 'water-v2.0.0-experimental'
logger = logging.getLogger(__name__)


class Reading(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    created_at: AwareDatetime
    ph: float | None
    temperature: float | None
    turbidity: float | None
    tds: float | None
    ph_noise_mv: float | None = None
    ph_mv: float | None = None
    ph_mv_min: float | None = None
    ph_mv_max: float | None = None
    rssi: float | None = None
    turb_mv: float | None = None
    uptime_s: float | None = None
    psu_status: bool | None = None


class InferenceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    pool_id: str = Field(min_length=1, max_length=100)
    mode: Literal['realtime', 'historical_replay']
    as_of: AwareDatetime | None = None
    readings: list[Reading] = Field(min_length=1, max_length=3000)

    @model_validator(mode='after')
    def time_contract(self):
        now = datetime.now(timezone.utc)
        if self.mode == 'historical_replay' and self.as_of is None:
            raise ValueError('Historical replay requires an explicit as_of timestamp')
        if self.mode == 'realtime' and self.as_of is not None:
            raise ValueError('Realtime uses the service clock')
        times = [row.created_at for row in self.readings]
        if len(set(times)) != len(times):
            raise ValueError('Duplicate measurement timestamps')
        if max(times) > (self.as_of or now):
            raise ValueError('Observation after prediction time')
        return self


def load_bundle(folder):
    record = json.loads((folder/'freeze.json').read_text(encoding='utf-8'))
    path = folder/'bundle.joblib'
    if hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256_bundle']:
        raise ValueError('Frozen model bundle failed checksum')
    # Artifacts must be installed by a trusted local operator. joblib is executable serialization.
    bundle = joblib.load(path)
    if bundle['version'] not in {VERSION,optimization.VERSION} or record['version'] != bundle['version']:
        raise ValueError('Model bundle version mismatch')
    return bundle


@asynccontextmanager
async def lifespan(app):
    app.state.bundle = None
    app.state.bundle_status = 'NOT_CONFIGURED'
    app.state.policy = read_policy()
    app.state.token = os.getenv('FISCYCLE_AI_SERVICE_TOKEN')
    app.state.research_risk = os.getenv('FISCYCLE_WATER_V2_ENABLE_RESEARCH_RISK') == '1'
    path = os.getenv('FISCYCLE_WATER_V2_ARTIFACTS')
    if path:
        try:
            app.state.bundle = load_bundle(Path(path))
            app.state.policy = app.state.bundle['policy']
            app.state.bundle_status = 'CHECKSUM_VERIFIED'
        except (OSError, ValueError, KeyError, TypeError, ImportError, EOFError):
            logger.exception('Water V2 model bundle could not be loaded')
            app.state.bundle_status = 'LOAD_FAILED'
    yield


app = FastAPI(title='Fiscycle Water AI Engine V2', version=VERSION, lifespan=lifespan)


@app.middleware('http')
async def service_access(request, call_next):
    token = request.app.state.token
    if request.url.path == '/health':
        return await call_next(request)
    if token:
        actual = request.headers.get('authorization', '').encode('utf-8')
        if not hmac.compare_digest(actual, ('Bearer '+token).encode('utf-8')):
            return JSONResponse({'detail':'Service credential required'}, status_code=401)
    elif request.client is None or request.client.host not in {'127.0.0.1','::1'}:
        return JSONResponse({'detail':'Tokenless mode accepts loopback only'}, status_code=403)
    return await call_next(request)


def readiness(spec):
    return spec.get('readiness', 'baseline_only' if spec['model'] is None else 'experimental')


@app.get('/health')
def health(request: Request):
    state = request.app.state
    bundle = state.bundle or {}
    return {'version':bundle.get('version',VERSION), 'ready':state.bundle is not None,
            'anomaly_rules':True, 'bundle_status':state.bundle_status, 'risk_model_available':False,
            'research_risk_models':len(bundle.get('risk',{}))}


@app.get('/models/status')
def status(request: Request):
    bundle = request.app.state.bundle
    specs = bundle['forecasts'] if bundle else {}
    risk_models = (bundle or {}).get('risk',{})
    config = (bundle or {}).get('optimized_policy',{})
    return {'version':(bundle or {}).get('version',VERSION), 'anomaly':{'readiness':'experimental' if bundle else 'baseline_only',
            'independent_ground_truth':False, 'method':'rule_based_and_isolation_forest' if bundle else 'rule_based'},
            'forecast':[{ 'parameter':p, 'horizon_minutes':h, 'readiness':readiness(specs[f'{p}:{h}']) if f'{p}:{h}' in specs else 'unavailable',
                          'method': specs[f'{p}:{h}']['algorithm'] if f'{p}:{h}' in specs else None} for p in PARAMETERS for h in HORIZONS],
            'risk':{'readiness':'experimental' if risk_models else 'unavailable','probabilities_available':False,
                    'historical_research_enabled':request.app.state.research_risk,
                    'targets':[{'parameter':p,'horizon_minutes':h,
                                'readiness':'experimental' if f'{p}:{h}' in risk_models else 'insufficient_data' if p in config.get('research_thresholds',{}) else 'unavailable'}
                               for p in (*PARAMETERS,'overall') for h in HORIZONS]}}


def wib(ts):
    return ts.tz_convert('Asia/Jakarta').isoformat()


def evaluate(payload, state, requested):
    as_of = pd.Timestamp(payload.as_of or datetime.now(timezone.utc)).tz_convert('UTC')
    rows = [{**r.model_dump(), 'pool_id':payload.pool_id} for r in payload.readings]
    policy, bundle = state.policy, state.bundle
    clean = prepare(pd.DataFrame(rows), policy)
    segment = clean.loc[clean.segment.eq(clean.segment.iloc[-1])]
    latest_ts = clean.index[-1]
    latest = clean.iloc[-1]
    stale = (as_of-latest_ts).total_seconds() > policy['stale_seconds']
    quality = {p:latest[f'{p}_qa'] for p in PARAMETERS}
    overall = 'STALE' if stale else 'INVALID' if 'INVALID' in quality.values() else 'PARTIAL' if 'MISSING' in quality.values() else 'VALID'
    model_reason = None
    if not bundle:
        model_reason = 'BUNDLE_UNAVAILABLE'
    elif payload.pool_id != bundle['pond_id']:
        model_reason = 'UNSEEN_POND'
    elif latest_ts <= pd.Timestamp(bundle['latest_fit_at']):
        model_reason = 'ORIGIN_PRECEDES_FROZEN_MODEL'
    available = model_reason is None and not stale
    cols = engineer(segment, policy)
    optimized = bool(bundle and 'optimized_policy' in bundle)
    enhanced = optimization.enrich(segment,cols,policy) if optimized else None
    result = {'version':bundle['version'] if bundle else VERSION, 'pool_id':payload.pool_id, 'mode':payload.mode,
              'provenance':'CALLER_PROVIDED_HISTORICAL' if payload.mode=='historical_replay' else 'CALLER_PROVIDED_SENSOR_HISTORY',
              'prediction_at_utc':as_of.isoformat(), 'prediction_at_wib':wib(as_of),
              'latest_observation_utc':latest_ts.isoformat(), 'data_quality':overall,
              'parameter_quality':quality}
    if 'anomaly' in requested or 'risk' in requested:
        recent = policy['confirm_readings']
        flags, scores = score_anomaly(segment.tail(recent), cols.tail(recent), bundle['anomaly'] if available else None, policy)
        if 'anomaly' in requested:
            reviews = {p:[k.upper() for k,v in flags[p].items() if bool(v.iloc[-1])] for p in PARAMETERS}
            current_scores = {k:float(v['scores'][-1]) for k,v in scores.items() if np.isfinite(v['scores'][-1])}
            alerted = [k for k,v in scores.items() if bool(v['flagged'][-1])]
            result['anomaly'] = {'status':'STALE' if stale else 'REVIEW' if alerted or any(reviews.values()) else 'NO_FLAG',
                'method':'rule_based_and_isolation_forest' if current_scores else 'rule_based',
                'readiness':'experimental' if current_scores else 'baseline_only', 'reason_codes':reviews,
                'score':current_scores.get('context',current_scores.get('point')), 'scores':current_scores,
                'alerted_views':alerted, 'operational_status':{p:None if stale or quality[p]!='VALID' or p not in policy['operational_thresholds']
                        else bool(flags[p]['operational_violation'].iloc[-1]) for p in PARAMETERS}}
            if optimized:
                runtime_v21.add_events(result['anomaly'],segment,cols,enhanced,bundle,available,stale)
        if 'risk' in requested:
            active = {p:None if stale or quality[p]!='VALID' or p not in policy['operational_thresholds']
                      else bool(flags[p]['persistent_violation'].iloc[-1]) for p in PARAMETERS}
            reason = 'NO_APPROVED_OPERATIONAL_THRESHOLDS' if not policy['operational_thresholds'] else 'NO_VALIDATED_CLASSIFIER'
            result['risk'] = [{'parameter':p, 'horizon_minutes':h, 'probability':None, 'risk_category':None,
                               'active_violation':active.get(p) if p!='overall' else True if any(v is True for v in active.values()) else False if all(v is False for v in active.values()) else None,
                               'readiness':'unavailable','reason_codes':[reason], 'method':None}
                              for p in (*PARAMETERS,'overall') for h in HORIZONS]
            if optimized:
                runtime_v21.add_research_risk(result['risk'],enhanced,bundle,available,payload,as_of,state.research_risk)
    if 'forecast' in requested:
        forecasts = []
        for p in PARAMETERS:
            for h in HORIZONS:
                spec = bundle['forecasts'].get(f'{p}:{h}') if bundle else None
                why = 'STALE' if stale else model_reason
                current = float(latest[p]) if pd.notna(latest[p]) else None
                if why is None and (spec is None or not bool(cols.warm.iloc[-1]) or current is None):
                    why = 'INSUFFICIENT_VALID_HISTORY'
                prediction = None
                if why is None:
                    try:
                        if optimized:
                            prediction = float(optimization.values(spec,enhanced.tail(1))[0])
                        else:
                            prediction = float(spec['model'].predict(cols.loc[:,spec['features']].tail(1))[0]) if spec['model'] is not None else current
                        if not math.isfinite(prediction):
                            prediction, why = None, 'NON_FINITE_MODEL_OUTPUT'
                    except (ValueError, RuntimeError, KeyError):
                        logger.exception('Water V2 forecast failed: %s +%d', p, h)
                        why = 'MODEL_ERROR'
                radius = None
                interval_method = 'chronological_absolute_residual_quantile'
                if prediction is not None:
                    if optimized and spec.get('band'):
                        radius = float(optimization.interval_width(spec,enhanced.tail(1))[0])
                        interval_method = spec['band']['method']
                    elif not optimized:
                        radius = spec['interval_radius']
                target = latest_ts+pd.Timedelta(minutes=h)
                forecasts.append({'parameter':p,'horizon_minutes':h,'target_at_utc':target.isoformat(),
                                  'target_at_wib':wib(target),'unit':policy['units'][p], 'current_value':current,
                                  'predicted_value':prediction,'expected_change':prediction-current if prediction is not None else None,
                                  'interval':{'lower':prediction-radius,'upper':prediction+radius,'nominal_coverage':policy['interval_coverage'],
                                              'method':interval_method,'readiness':'experimental'} if radius is not None else None,
                                  'method':spec['algorithm'] if prediction is not None else None,
                                  'readiness':readiness(spec) if prediction is not None else 'insufficient_data' if why=='INSUFFICIENT_VALID_HISTORY' else 'unavailable',
                                  'reason_code':why})
        result['forecast'] = forecasts
    return result


def inference(payload, request, domains):
    try:
        return evaluate(payload, request.app.state, domains)
    except ValueError as exc:
        raise HTTPException(422, 'Invalid chronological sensor history') from exc


@app.post('/predict/anomaly')
def anomaly(payload: InferenceRequest, request: Request):
    return inference(payload, request, {'anomaly'})


@app.post('/predict/forecast')
def forecast(payload: InferenceRequest, request: Request):
    return inference(payload, request, {'forecast'})


@app.post('/predict/risk')
def risk(payload: InferenceRequest, request: Request):
    return inference(payload, request, {'risk'})


@app.post('/predict/all')
def predict_all(payload: InferenceRequest, request: Request):
    return inference(payload, request, {'anomaly','forecast','risk'})
