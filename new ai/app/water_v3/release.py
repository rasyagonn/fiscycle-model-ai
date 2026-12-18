"""Functional release overlay. Frozen estimators and the V3 data pipeline stay intact."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.water_v2.data import HORIZONS, PARAMETERS, prepare, read_policy
from app.water_v2.optimization import policy as v21_policy
from .model import UNITS, inference as frozen_inference, redact as remove_raw_scores
from .explain import NAMES, forecast_evidence, status_evidence
from .trajectory import forecasts as trajectory_forecasts

RELEASE = '3.1.0'
DEFAULT_POLICY = Path(__file__).with_name('final_policy.json')


class StrictConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, str_strip_whitespace=True)


class Range(StrictConfig):
    minimum: float | None = None
    maximum: float | None = None
    margin: float = Field(gt=0)
    unit: str
    source: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    approval: Literal['RESEARCH_ONLY_UNAPPROVED']

    @model_validator(mode='after')
    def limits(self):
        if self.minimum is None and self.maximum is None:
            raise ValueError('At least one threshold is required')
        if self.minimum is not None and self.maximum is not None and self.minimum >= self.maximum:
            raise ValueError('Threshold interval must be increasing')
        if self.minimum is not None and self.maximum is not None and 2*self.margin > self.maximum-self.minimum:
            raise ValueError('Two-sided proximity margins must not overlap')
        return self


class Weights(StrictConfig):
    current: float = Field(ge=0,le=1)
    forecast: float = Field(ge=0,le=1)
    trend: float = Field(ge=0,le=1)
    volatility: float = Field(ge=0,le=1)
    anomaly: float = Field(default=0,ge=0,le=1)
    duration: float = Field(default=0,ge=0,le=1)

    @model_validator(mode='after')
    def normalized(self):
        if not math.isclose(sum(self.model_dump().values()),1.):
            raise ValueError('Risk weights must sum to one')
        return self


class Scores(StrictConfig):
    moderate: float = Field(gt=0,lt=100)
    high: float = Field(gt=0,lt=100)
    crossing_floor: float = Field(ge=0,le=100)
    observed_excursion_floor: float = Field(ge=0,le=100)
    trend_window_minutes: int = Field(ge=5,le=120)
    trend_displacement_margin_multiple: float = Field(gt=0,le=10)
    weights: Weights
    use_experimental_intervals: bool = False

    @model_validator(mode='after')
    def ordered(self):
        if not self.moderate < self.high <= self.crossing_floor <= self.observed_excursion_floor:
            raise ValueError('Risk category and excursion floors must be ordered')
        return self


class Policy(StrictConfig):
    version: str = Field(min_length=1,max_length=120)
    pond_thresholds: dict[str,dict[str,Range]]
    score: Scores

    @model_validator(mode='after')
    def consistent_units(self):
        for limits in self.pond_thresholds.values():
            for p,rule in limits.items():
                if p not in UNITS or rule.unit!=UNITS[p]:
                    raise ValueError(f'Invalid parameter or unit for {p}')
                if p in ('turbidity','tds') and rule.minimum is None and rule.maximum is not None and not 0<rule.margin<=rule.maximum:
                    raise ValueError(f'{p} upper-limit proximity margin exceeds its nonnegative measurement range')
        return self


def load_policy(path=None):
    cfg=Policy.model_validate_json(Path(path or DEFAULT_POLICY).read_text(encoding='utf-8'))
    body=cfg.model_dump()
    fingerprint=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()[:12]
    return {**body,'identifier':f'{cfg.version}+{fingerprint}'}


def fallback_bundle(config):
    """Rules and persistence require no deserialization or learned parameters."""
    base={**read_policy(),'units':UNITS}
    cfg=v21_policy()
    return {'version':'water-v3-rules-only','pond_id':'catfish_control','policy':base,
            'latest_fit_at':'1970-01-01T00:00:00Z','anomaly':None,'risk':{},
            'optimized_policy':{**cfg,'research_thresholds':config['pond_thresholds'].get('catfish_control',{}),
                                 'risk_registry_version':config['identifier'],'operational_thresholds':{}},
            'forecasts':{f'{p}:{h}':{'parameter':p,'horizon':h,'algorithm':'persistence','kind':'persistence',
                                     'model':None,'readiness':'baseline_only'} for p in PARAMETERS for h in HORIZONS}}


def category(score,settings):
    if score is None:
        return None
    return 'high' if score>=settings['high'] else 'moderate' if score>=settings['moderate'] else 'low'


def close(distance,margin):
    return float(np.clip(1-distance/margin,0,1))


def bounds(rule):
    return [('lower',rule['minimum'],-1)]*(rule['minimum'] is not None)+[('upper',rule['maximum'],1)]*(rule['maximum'] is not None)


def risk_context(series,settings):
    window=series.loc[series.index[-1]-pd.Timedelta(minutes=settings['trend_window_minutes']):].dropna()
    duration=(window.index[-1]-window.index[0]).total_seconds()/60 if len(window)>=2 else 0
    slope=None
    if len(window)>=3 and duration>=4:
        time=(window.index-window.index[0]).total_seconds()/60
        slope=float(np.polyfit(np.asarray(time),window.to_numpy(),1)[0])
    volatility=float(window.quantile(.9)-window.quantile(.1)) if len(window)>=3 else None
    return slope,volatility


def heuristic(p,h,rule,frame,forecasts,base,settings,anomaly=None):
    samples=frame[p]
    value=float(samples.iloc[-1])
    slope,volatility=risk_context(samples,settings)
    forecasts=[r for r in forecasts if r['horizon_minutes']<=h and r['predicted_value'] is not None]
    required=base['confirm_readings']
    peak=None
    for side,limit,direction in bounds(rule):
        margin=rule['margin']
        cur=direction*(limit-value)
        projected=[(r['horizon_minutes'],float(r['predicted_value'])) for r in forecasts]
        distances=[direction*(limit-v) for _,v in projected]
        first_crossing=next((k for (k,_),d in zip(projected,distances) if d<0),None)
        crossing=first_crossing is not None
        forecast_risk=max([close(cur,margin)]+[close(d,margin) for d in distances])
        touches_band=False
        if settings['use_experimental_intervals']:
            field='upper' if direction==1 else 'lower'
            touches_band=any(r['interval'] and direction*(limit-r['interval'][field])<=0 for r in forecasts)
            if touches_band:
                forecast_risk=max(forecast_risk,.5)
        towards=max(0.,direction*slope) if slope is not None else 0.
        drift=min(h*towards,settings['trend_displacement_margin_multiple']*margin)
        trend_risk=close(cur-drift,margin)
        current_risk=close(cur,margin)
        variability=min((volatility or 0.)/margin,1.)*max(current_risk,forecast_risk)
        w=settings['weights']
        raw_outside=cur<0
        outside_run=(direction*(limit-samples)<0).to_numpy()[::-1].cumprod().sum() if raw_outside else 0
        outside_minutes=(samples.index[-1]-samples.index[-outside_run]).total_seconds()/60 if outside_run else 0.
        anomaly=anomaly or {}
        anomaly_pressure=(1. if anomaly.get('status')=='anomaly' else .5 if anomaly.get('status')=='warning' else 0.)
        same_direction_change=direction*(anomaly.get('numerical_evidence',{}).get('signed_change') or 0.)>0
        components={'current':current_risk,'forecast':forecast_risk,'trend':trend_risk,'volatility':variability,
                    'anomaly':anomaly_pressure*max(current_risk,forecast_risk) if raw_outside or same_direction_change else 0.,
                    'duration':min(outside_minutes/max(1.,settings['trend_window_minutes']),1.)}
        breakdown={key:100*w.get(key,0.)*value for key,value in components.items()}
        score=sum(breakdown.values())
        crossing_bonus=max(0.,settings['crossing_floor']-score) if crossing or cur-drift<0 else 0.
        score+=crossing_bonus
        tail=samples.tail(required)
        active=bool(len(tail)==required and bool((direction*(limit-tail)<0).all())) if raw_outside else False
        excursion_bonus=max(0.,settings['observed_excursion_floor']-score) if raw_outside else 0.
        score+=excursion_bonus
        breakdown.update(crossing_floor=crossing_bonus,observed_excursion_floor=excursion_bonus)
        reasons=['RESEARCH_EXCURSION_INDICATOR']
        if raw_outside:
            reasons.append('ACTIVE_RESEARCH_EXCURSION' if active else 'CURRENT_OUTSIDE_AWAITING_CONFIRMATION')
        if crossing:
            reasons.append('FORECAST_CROSSES_RESEARCH_THRESHOLD')
        elif forecast_risk>=.5:
            reasons.append('FORECAST_APPROACHES_RESEARCH_THRESHOLD')
        if touches_band:
            reasons.append('EXPERIMENTAL_INTERVAL_TOUCHES_RESEARCH_THRESHOLD')
        trend_crossing=cur/towards if towards>0 and cur>0 and cur/towards<=h else None
        if trend_crossing is not None:
            reasons.append('LOCAL_TREND_CROSSING_ESTIMATE')
        if slope is None:
            reasons.append('SHORT_HISTORY_PROXIMITY_AND_PERSISTENCE')
        if volatility is not None and volatility>=margin:
            reasons.append('RECENT_VARIABILITY')
        method='forecast_trend_proximity' if projected and slope is not None else 'forecast_and_threshold_proximity' if projected else 'threshold_proximity'
        state=('CONFIRMED_EXCURSION' if active else 'OBSERVED_OUTSIDE' if raw_outside else
               'PREDICTED_CROSSING' if crossing else 'TREND_CROSSING_ESTIMATE' if trend_crossing is not None else
               'APPROACHING_THRESHOLD' if forecast_risk>=.5 else 'NO_SIGNIFICANT_INDICATION')
        score=round(float(np.clip(score,0,100)),4)
        candidate={'score':score,'method':method,'reason_codes':reasons,'indicator_state':state,
                   'risk_level':category(score,settings),'score_components':breakdown,'component_inputs':components,
                   'current_value':value,'threshold_value':limit,'margin':margin,'outside_duration_minutes':outside_minutes,
                   'first_forecast_crossing_minutes':first_crossing,
                   'first_forecast_crossing_at_utc':next((r.get('target_at_utc') for r in forecasts
                       if r['horizon_minutes']==first_crossing),None),
                   'first_forecast_crossing_value':next((v for k,v in projected if k==first_crossing),None),
                   'last_forecast_value':projected[-1][1] if projected else None,
                   'threshold_side':side,'distance_to_threshold':cur,'slope_per_minute':slope,'recent_range_p90_p10':volatility,
                   'estimated_crossing_minutes':trend_crossing,
                   'observed_outside':raw_outside,'active_violation':active,'forecast_points_used':[k for k,_ in projected]}
        if peak is None or candidate['score']>peak['score']:
            peak=candidate
    return peak


def valid_classifier(bundle,ranges,pond,parameter,coverage):
    if pond!=bundle['pond_id']:
        return False
    frozen=bundle['optimized_policy']['research_thresholds']
    keys=PARAMETERS if parameter=='overall' else (parameter,)
    return set(keys)<=set(coverage) and all(p in frozen and p in ranges and
        all(frozen[p].get(k)==ranges[p].get(k) for k in ('minimum','maximum')) for p in keys)


def apply_score(row,heur,settings):
    if not heur:
        return
    row.update(risk_score=heur['score'],risk_level=heur.get('risk_level',category(heur['score'],settings)),score_type='heuristic',
               method=heur['method'],reason_codes=heur['reason_codes'],active_violation=heur['active_violation'],
               active_violation_scope='RESEARCH_THRESHOLD_CONFIRMED_READINGS',
               prediction_scope='CURRENT_RESEARCH_EXCURSION_REVIEW' if heur['observed_outside'] else 'FUTURE_RESEARCH_EXCURSION_INDICATOR',
               research_warning=heur['score']>=settings['high'],readiness='experimental',status='available',
               probability_reliability='HEURISTIC_NOT_A_PROBABILITY')
    if 'score_components' in heur:
        level={'high':'tinggi','moderate':'sedang','low':'rendah'}[row['risk_level']]
        part=max(heur['score_components'],key=heur['score_components'].get)
        labels={'current':'kedekatan bacaan terakhir','forecast':'kedekatan proyeksi','trend':'tren perubahan',
                'volatility':'variasi bacaan','anomaly':'flag anomali','duration':'durasi pelampauan',
                'crossing_floor':'lantai skor untuk proyeksi pelampauan',
                'observed_excursion_floor':'lantai skor untuk bacaan di luar ambang',
                'cumulative_floor':'skor horizon sebelumnya'}
        extra=(f' Kontribusi terbesar berasal dari {labels[part]} ({heur["score_components"][part]:.2f} poin).'
               if heur['score_components'][part]>0 else '')
        check=('Periksa bacaan sensor terhadap ambang riset dan bandingkan dengan pengukuran berikutnya.'
               if row['risk_level']!='low' else 'Pantau pembacaan berikutnya sesuai jadwal.')
        row.update(indicator_state=heur['indicator_state'],score_components=heur['score_components'],
                   risk_classification=row['risk_level'].upper(),recommended_checks=[check],
                   estimated_crossing_at_utc=heur['first_forecast_crossing_at_utc'],
                   explanation=f'Indikator {NAMES[row["parameter"]]} {level} ({heur["score"]:.2f}/100).'
                       f' Bacaan {heur["current_value"]:.5g} dan ambang yang dinilai {heur["threshold_value"]:.5g} '
                       f'{row["threshold"]["unit"]}.{extra}')


def infer(rows,pool,origin,issued,mode,bundle,shadow_allowed,config=None,trajectory=None):
    config=config or load_policy()
    response=frozen_inference(rows,pool,origin,issued,mode,bundle,shadow_allowed)
    response['release_version']=RELEASE
    if bundle['anomaly'] is None:
        response['warnings'].append('LEARNED_ARTIFACT_UNAVAILABLE_RULES_ONLY')
    source=prepare(pd.DataFrame([{**r,'pool_id':pool} for r in rows]),bundle['policy'])
    clean=source.loc[source.segment.eq(source.segment.iloc[-1])]
    quality=response['parameter_quality']
    quality_bad=response['data_quality']=='STALE'
    latest=clean.index[-1]
    anomaly=response['anomaly']
    anomaly['legacy_status']=anomaly['status']
    anomaly['event_timestamp']=response['observed_at']
    anomaly['event_id']=None
    anomaly['parameters']={}
    for p in PARAMETERS:
        flags=anomaly['reason_codes'][p]
        state=('invalid_data' if quality_bad or quality[p]=='INVALID' else 'insufficient_data' if quality[p]=='MISSING'
               else 'anomaly' if any(x in flags for x in ('sudden_increase','sudden_decrease','unusual_temporal'))
               else 'warning' if flags else 'normal')
        anomaly['parameters'][p]={'status':state,'reason_codes':flags,'data_quality':'STALE' if quality_bad else quality[p],
                                  'operational_violation':None,'unit':UNITS[p],'method':'parameter_sensor_rules_and_context'}
        status_evidence(clean,p,anomaly['parameters'][p],anomaly,bundle,issued)
    states={r['status'] for r in anomaly['parameters'].values()}
    anomaly['status']=('invalid_data' if quality_bad or 'invalid_data' in states else 'anomaly' if 'anomaly' in states
                       else 'warning' if 'warning' in states or anomaly['reason_codes'].get('multivariate')
                       else 'insufficient_data' if 'insufficient_data' in states else 'normal')
    anomaly['severity']={'invalid_data':'data_quality','anomaly':'review','warning':'review','normal':'none','insufficient_data':'unavailable'}[anomaly['status']]
    anomaly['data_quality']=response['data_quality']
    anomaly['score_type']='UNSCALED_ISOLATION_FOREST' if anomaly['score'] is not None else None

    for row in response['forecast']:
        spec=bundle['forecasts'][f"{row['parameter']}:{row['horizon_minutes']}"]
        selected_statistical=spec['kind'] in {'persistence','median','ewma','seasonal','drift'}
        if (row['reason_code'] in {'UNSEEN_POND','ORIGIN_PRECEDES_FROZEN_MODEL'} and row['current_value'] is not None
                and not quality_bad and pd.Timestamp(row['target_at_utc'])>issued):
            row.update(predicted_value=row['current_value'],expected_change=0.,method='persistence',readiness='baseline_only')
        elif row['predicted_value'] is not None and not selected_statistical and spec.get('model') is None:
            row.update(predicted_value=row['current_value'],expected_change=0.,method='persistence',
                       readiness='baseline_only',reason_code='MODEL_COMPONENT_UNAVAILABLE')
        elif row['predicted_value'] is not None:
            limits=bundle['policy']['validity'][row['parameter']]
            value=row['predicted_value']
            if ((limits.get('minimum') is not None and value<limits['minimum']) or
                    (limits.get('maximum') is not None and value>limits['maximum']) or value in limits.get('sentinels',[])):
                row.update(predicted_value=row['current_value'],expected_change=0.,method='persistence',
                           readiness='baseline_only',reason_code='MODEL_OUTPUT_OUTSIDE_VALIDITY_RANGE')
        row.update(model_version=bundle['version'],issued_at=response['inference_at'],
                   status='available' if row['predicted_value'] is not None else 'unavailable',
                   fallback=row['method']=='persistence' and row['reason_code'] is not None,
                   lower_interval=None,upper_interval=None)
        row['forecast_kind']=('unavailable' if row['predicted_value'] is None else 'fallback' if row['fallback'] or bundle['anomaly'] is None and row['method']=='persistence' else
                              'trained_ml' if not selected_statistical else 'selected_statistical')
    ranges=config['pond_thresholds'].get(pool,{})
    curves=trajectory_forecasts(clean,quality,quality_bad,issued,pool,bundle['policy'],response['forecast'],trajectory)
    for p,curve in curves.items():
        forecast_evidence(curve,anomaly['parameters'][p],ranges.get(p))
    response['forecast_trajectory']=curves
    response['risk_policy']={'version':config['identifier'],'score':config['score'],'thresholds':ranges}
    settings=config['score']
    scores={}
    for row in (r for r in response['risk'] if r['parameter']!='overall'):
        p,h=row['parameter'],row['horizon_minutes']
        spec=bundle['risk'].get(f'{p}:{h}')
        heuristic_value=None
        if not quality_bad and p in ranges and quality[p]=='VALID' and latest+pd.Timedelta(minutes=h)>issued:
            heuristic_value=heuristic(p,h,ranges[p],clean,curves[p]['points'],bundle['policy'],settings,anomaly['parameters'][p])
            prior=scores.get((p,h-30)) if h in (30,60) else scores.get((p,60))
            if prior and prior['score']>heuristic_value['score']:
                components=heuristic_value['score_components']
                components['cumulative_floor']=prior['score']-sum(components.values())
                heuristic_value.update(score=prior['score'],risk_level=prior['risk_level'])
                heuristic_value['reason_codes'].append('CUMULATIVE_HEURISTIC_FLOOR')
            scores[p,h]=heuristic_value
        # Classifier metadata is confined to research access and its matching frozen label policy.
        classifier_value=(row['research_score'] if heuristic_value and not heuristic_value['observed_outside'] and
                          spec and spec['model'] is not None and valid_classifier(bundle,ranges,pool,p,[p]) else None)
        row.update(risk_score=None,risk_probability=None,risk_level=None,score_type=None,method=None,
                   threshold_policy_version=config['identifier'],threshold_approval_status='RESEARCH_ONLY_UNAPPROVED' if p in ranges else 'UNAVAILABLE',
                   active_violation=None,readiness='unavailable',model_version=bundle['version'],status='unavailable',
                   research_score=classifier_value,threshold=ranges.get(p),heuristic_indicator=heuristic_value,
                   indicator_state='INSUFFICIENT_DATA',risk_classification=None,score_components=None,
                   explanation=f'Indikator {NAMES[p]} belum dapat dihitung untuk horizon ini.',recommended_checks=[],
                   classifier={'method':spec['algorithm'],'score':classifier_value,'score_type':'raw_classifier_score',
                               'policy_version':bundle['optimized_policy']['risk_registry_version']} if classifier_value is not None else None)
        apply_score(row,heuristic_value,settings)
        if not heuristic_value:
            row['coverage']=[]
            row['reason_codes']=['STALE' if quality_bad else 'THRESHOLD_NOT_CONFIGURED_FOR_POND' if p not in ranges else
                                 'INVALID_OR_MISSING_MEASUREMENT' if quality[p]!='VALID' else 'TARGET_ALREADY_PASSED']
        else:
            row['coverage']=[p]
            if classifier_value is not None:
                score=round(100*classifier_value,4)
                row.update(risk_score=score,risk_level=category(score,settings),score_type='raw_classifier_score',
                           method=spec['algorithm'],research_warning=classifier_value>=spec['cutoff'],
                           probability_reliability='RAW_SCORE_NOT_CALIBRATED',reason_codes=['MATCHING_FROZEN_EXPERIMENTAL_CLASSIFIER'],
                           risk_classification=category(score,settings).upper(),score_components=None,
                           explanation=f'Skor classifier riset {NAMES[p]} {score:.2f}/100. Rincian komponen tersedia untuk indikator heuristik pendamping.')
    for row in (r for r in response['risk'] if r['parameter']=='overall'):
        h=row['horizon_minutes']
        covered={p:scores[p,h] for p in PARAMETERS if (p,h) in scores}
        winner=max(covered,key=lambda p:covered[p]['score']) if covered else None
        value=covered[winner]['score'] if winner else None
        spec=bundle['risk'].get(f'overall:{h}')
        raw=row['research_score'] if valid_classifier(bundle,ranges,pool,'overall',covered) else None
        raw=raw if spec and spec['model'] is not None and not any(v['observed_outside'] for v in covered.values()) else None
        row.update(risk_score=value,risk_probability=None,risk_level=category(value,settings),score_type='heuristic' if covered else None,
                   method='max_parameter_heuristic' if covered else None,active_violation=any(v['active_violation'] for v in covered.values()) if covered else None,
                   active_violation_scope='RESEARCH_THRESHOLDS_ON_COVERED_PARAMETERS',coverage=list(covered),
                   prediction_scope='CURRENT_RESEARCH_EXCURSION_REVIEW' if any(v['observed_outside'] for v in covered.values()) else
                                    'FUTURE_RESEARCH_EXCURSION_INDICATOR' if covered else None,
                   coverage_scope='FOUR_PARAMETER_HEURISTIC' if len(covered)==4 else 'PARTIAL_MEASURED' if covered else 'NONE',
                   probability_reliability='HEURISTIC_NOT_A_PROBABILITY' if covered else 'UNAVAILABLE',
                   highest_contributing_parameter=winner,contributing_factors={p:v['reason_codes'] for p,v in covered.items()},
                   readiness='experimental' if covered else 'unavailable',status='available' if covered else 'unavailable',
                   risk_classification=category(value,settings).upper() if covered else None,
                   indicator_state=covered[winner]['indicator_state'] if covered else 'INSUFFICIENT_DATA',
                   score_components=covered[winner]['score_components'] if covered else None,
                   estimated_crossing_at_utc=covered[winner]['first_forecast_crossing_at_utc'] if covered else None,
                   explanation=(f'Indikator keseluruhan {value:.2f}/100 mengikuti skor tertinggi, '
                                f'yaitu {NAMES[winner]}, dari {len(covered)} sensor yang tercakup.'
                                if covered else 'Indikator keseluruhan belum tersedia untuk horizon ini.'),
                   recommended_checks=[f'Tinjau bacaan dan proyeksi {NAMES[winner]}.'] if covered else [],
                   model_version=bundle['version'],threshold_policy_version=config['identifier'],threshold_approval_status='RESEARCH_ONLY_UNAPPROVED' if covered else 'UNAVAILABLE',
                   research_score=raw,research_warning=value>=settings['high'] if value is not None else None,
                   classifier={'method':spec['algorithm'],'score':raw,'score_type':'raw_classifier_score','coverage_scope':'FOUR_PARAMETER_RESEARCH_UNION',
                               'policy_version':bundle['optimized_policy']['risk_registry_version']} if raw is not None else None,
                   reason_codes=['MAXIMUM_OF_COVERED_PARAMETER_INDICATORS']+(['PARTIAL_COVERAGE'] if len(covered)<4 else []) if covered else
                                ['STALE' if quality_bad else 'NO_VALID_COVERED_PARAMETERS'])
    for row in response['forecast']:
        # Existing bands failed independent coverage. Retain point forecasts without publishing those bands.
        row['interval']=None
        row['interval_status']='UNAVAILABLE_UNVALIDATED_COVERAGE'
    return response


def public_view(result,config):
    if 'risk' not in result:
        return result
    safe=remove_raw_scores(result)
    for row in safe.get('risk',[]):
        row.pop('classifier',None)
        if row.get('score_type')=='raw_classifier_score':
            apply_score(row,row['heuristic_indicator'],config['score'])
            row.pop('research_warning',None)
    return safe


def grouped_view(result):
    out=deepcopy(result)
    for domain in ('forecast','risk'):
        if domain in out:
            groups={}
            for row in out[domain]:
                groups.setdefault(row['parameter'],{})[str(row['horizon_minutes'])]=row
            out[domain]=groups
    out['data_quality']={'status':out['data_quality'],'history_available':out.get('history_available'),
                         'parameters':out.get('parameter_quality',{})}
    return out
