"""Deterministic evidence and rendering. Provider output selects IDs, never facts."""
import math

from .explain import NAMES
from .model import UNITS
from .storage import utc

HORIZONS = (30, 60, 120)
ANOMALY_LABELS = {'normal':'tanpa flag', 'warning':'perlu diperiksa', 'anomaly':'anomali',
                  'invalid_data':'data invalid', 'insufficient_data':'data belum cukup'}
LEVELS = {'low':'rendah','moderate':'sedang','high':'tinggi'}
DIRECTIONS = {'increasing':'naik', 'decreasing':'turun', 'stable':'tetap'}
REASONS = {
    'SUDDEN_SPIKE':'lonjakan mendadak', 'SUDDEN_DROP':'penurunan mendadak',
    'HISTORICAL_DEVIATION':'deviasi historis', 'ABNORMAL_RATE_OF_CHANGE':'laju perubahan tidak lazim',
    'SUSTAINED_ABNORMAL_PATTERN':'deviasi bertahan', 'EXCESSIVE_FLUCTUATION':'fluktuasi tinggi',
    'MULTIVARIATE_DEVIATION':'deviasi gabungan sensor', 'STUCK_SENSOR':'nilai tidak berubah',
    'INVALID_SENSOR_VALUE':'nilai sensor invalid', 'MISSING_DATA':'bacaan hilang',
    'STALE_DATA':'bacaan kedaluwarsa', 'INSUFFICIENT_HISTORY':'histori terbatas',
    'NORMAL_SENSOR_PATTERN':'tanpa flag', 'POSSIBLE_SENSOR_FAULT':'indikasi gangguan sensor',
}
CHECKS = {
    'timing':'Periksa waktu pembacaan terakhir dan koneksi perangkat.',
    'compare':'Bandingkan bacaan dengan pengukuran pembanding yang tersedia.',
    'observe':'Periksa pembacaan berikutnya dan lihat apakah arah perubahan berlanjut.',
    'sensor':'Periksa apakah sensor masih mengirim bacaan yang berbeda pada waktu berikutnya.',
    'config':'Periksa ambang, versi policy dan sumber data yang dipakai untuk kolam ini.',
}
COMPONENTS = {'current':'kedekatan bacaan', 'forecast':'kedekatan prakiraan', 'trend':'arah perubahan',
              'volatility':'variasi bacaan', 'anomaly':'flag anomali', 'duration':'durasi pelampauan',
              'crossing_floor':'penyesuaian untuk proyeksi pelampauan',
              'observed_excursion_floor':'penyesuaian untuk pelampauan yang teramati',
              'cumulative_floor':'indikator pada horizon sebelumnya'}


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def ind(value):
    return str(value).replace('.',',')


def at_horizon(payload, domain, parameter, horizon):
    data=payload.get(domain,{})
    if isinstance(data,list):
        return next((r for r in data if r['parameter']==parameter and r['horizon_minutes']==horizon),{})
    return data.get(parameter,{}).get(str(horizon),{})


def evidence_for(payload, horizon, fresh):
    facts={}
    checks={'observe':[]}
    causes=[]
    limitations=[]
    anomalies={}
    trends={}
    risk_levels={}
    disagreements=[]
    policy=payload.get('risk_policy',{})
    thresholds=policy.get('thresholds',{})
    quality=payload.get('parameter_quality',{})
    rows=payload.get('history_available')
    context_curves={}

    def add(kind, parameter, label, values):
        identifier=f'{kind}_{parameter}'
        facts[identifier]={'id':identifier,'domain':kind,'parameter':parameter,'text':label,'values':values}
        return identifier

    for p,name in NAMES.items():
        a=payload.get('anomaly',{}).get('parameters',{}).get(p,{})
        curve=payload.get('forecast_trajectory',{}).get(p,{})
        lookup=curve.get('summaries',{}).get(str(horizon),{})
        target=at_horizon(payload,'forecast',p,horizon)
        indicator=at_horizon(payload,'risk',p,horizon)
        current=a.get('current_value',curve.get('current_value',target.get('current_value')))
        unit=UNITS[p]
        q=a.get('data_quality',quality.get(p))
        status=a.get('status')
        anomalies[p]=status
        recent=a.get('numerical_evidence',{})

        if q not in ('VALID',None) or not number(current):
            label=f'Bacaan {name} tidak tersedia untuk penilaian terkini.'
            limitations.append(f'Bacaan {name} hilang, invalid atau kedaluwarsa.')
            checks['timing']=[]
        else:
            qualifier='terakhir tercatat' if not fresh else 'terukur'
            label=f'{name} {qualifier} {ind(current)} {unit}.'
        add('current',p,label,{'current_value':current,'unit':unit,'data_quality':q,
                               'historical_range':recent.get('recent_range_30m'),
                               'history_minutes':recent.get('history_minutes')})

        codes=[c for c in a.get('explanation_reason_codes',[]) if c in REASONS]
        if 'INSUFFICIENT_HISTORY' in codes:
            limitations.append(f'Konteks historis {name} terbatas.')
        if status in ('anomaly','warning') and fresh:
            code=next((c for c in codes if c not in ('NORMAL_SENSOR_PATTERN','INSUFFICIENT_HISTORY')),None)
            label=f'{name} ditandai {ANOMALY_LABELS[status]}'
            if code:
                label+=f' karena {REASONS[code]}'
            label+='.'
            change=recent.get('signed_change')
            if number(change):
                label+=f' Perubahan dari bacaan sebelumnya {ind(change)} {unit}.'
            eid=add('anomaly',p,label,{'reason_codes':codes,'anomaly_score':a.get('anomaly_score'),
                                      'anomaly_type':code,'previous_value':a.get('previous_value'),
                                      'change':change,'rate_per_minute':recent.get('change_per_minute'),
                                      'related_sensor_patterns':a.get('related_sensor_patterns',{})})
            checks.setdefault('compare',[]).append(eid)
            if 'STUCK_SENSOR' in codes and number(recent.get('flatline_minutes')):
                checks.setdefault('sensor',[]).append(eid)
                causes.append({'hypothesis':f'Pembacaan {name} mungkin tidak diperbarui.',
                               'confirmation':'memerlukan pemeriksaan','evidence_id':eid})

        future=target.get('predicted_value')
        method=target.get('method')
        direction=lookup.get('trend_direction')
        if direction not in DIRECTIONS and number(current) and number(future):
            direction='increasing' if future>current else 'decreasing' if future<current else 'stable'
        trends[p]=direction if number(future) else None
        if number(future) and number(current) and fresh:
            label=f'{name} diprakirakan {DIRECTIONS[direction]} dari {ind(current)} ke {ind(future)} {unit} pada +{horizon} menit.'
            crossing=lookup.get('estimated_crossing')
            if crossing and number(crossing.get('horizon_minutes')):
                label+=f' Titik di luar ambang riset pertama pada +{ind(crossing["horizon_minutes"])} menit.'
            add('forecast',p,label,{'predicted_value':future,'current_value':current,'unit':unit,
                                   'horizon_minutes':horizon,'direction':direction,'method':method,
                                   'estimated_crossing':crossing,'interval':target.get('interval'),
                                   'change_per_minute':recent.get('change_per_minute'),
                                   'fallback':target.get('fallback')})
            context_curves[p]=[(point['horizon_minutes'],point['predicted_value'])
                               for point in curve.get('points',[])[:40] if point['horizon_minutes']<=horizon]

        risk_levels[p]=indicator.get('risk_level')
        rule=indicator.get('threshold') or {}
        if policy and indicator and (indicator.get('threshold_policy_version')!=policy.get('version')
                or (rule and rule!=thresholds.get(p))):
            disagreements.append(f'Ambang atau versi policy {name} berbeda antar-output.')
        if fresh and number(indicator.get('risk_score')):
            level=LEVELS.get(indicator.get('risk_level'),'belum diklasifikasikan')
            label=f'Indikator {name} {level}, {ind(indicator["risk_score"])}/100.'
            heur=indicator.get('heuristic_indicator') or {}
            components=heur.get('score_components') or {}
            major=max(components,key=components.get) if components else None
            if major in COMPONENTS and components[major]>0:
                label+=f' Kontribusi terbesar adalah {COMPONENTS[major]}.'
            if indicator.get('active_violation') is True:
                label+=' Pelampauan ambang riset sedang terkonfirmasi.'
            add('risk',p,label,{'risk_score':indicator['risk_score'],'risk_level':indicator.get('risk_level'),
                              'threshold':rule,'score_components':components,
                              'active_violation':indicator.get('active_violation'),
                              'distance':heur.get('distance_to_threshold'),'crossing':heur.get('first_forecast_crossing_minutes')})

    overall=at_horizon(payload,'risk','overall',horizon)
    winner=overall.get('highest_contributing_parameter')
    overall_score=overall.get('risk_score')
    scores={p:facts[f'risk_{p}']['values']['risk_score'] for p in NAMES if f'risk_{p}' in facts}
    if overall and policy and overall.get('threshold_policy_version')!=policy.get('version'):
        disagreements.append('Versi policy risiko keseluruhan berbeda.')
    if scores and (not number(overall_score) or abs(overall_score-max(scores.values()))>1e-6
                   or winner not in scores or abs(scores[winner]-overall_score)>1e-6):
        disagreements.append('Indikator keseluruhan atau kontributor tidak cocok dengan maksimum skor sensor.')
    if fresh and number(overall_score):
        label=f'Indikator keseluruhan {ind(overall_score)}/100 pada +{horizon} menit.'
        if winner in NAMES and not disagreements:
            label+=f' Kontributor utama adalah {NAMES[winner]}.'
        add('risk','overall',label,{'risk_score':overall_score,'risk_level':overall.get('risk_level'),
                                 'coverage':overall.get('coverage',[]),'highest_contributing_parameter':winner})
        if overall.get('risk_level') in ('moderate','high'):
            checks.setdefault('compare',[]).append('risk_overall')
    elif fresh:
        limitations.append('Indikator keseluruhan belum dapat dihitung.')

    if disagreements:
        checks['config']=[]
        add('limitation','configuration',' '.join(disagreements),{})
    if not fresh:
        checks['timing']=[]
        limitations.insert(0,'Bacaan sudah melewati batas freshness. Periksa pembaruan sensor.')
    if not any(key.startswith('forecast_') for key in facts):
        limitations.append('Prakiraan horizon ini belum tersedia untuk penilaian terkini.')
    if not any(f['values'].get('interval') for f in facts.values() if f['domain']=='forecast'):
        limitations.append('Interval ketidakpastian belum tersedia.')
    if not causes:
        limitations.append('Penyebab fisik belum diketahui dan memerlukan pemeriksaan lanjutan.')
    priority=('PERLU_VERIFIKASI_DATA' if disagreements or not fresh or not scores else
              'TINGGI' if overall.get('risk_level')=='high' or 'anomaly' in anomalies.values() else
              'SEDANG' if overall.get('risk_level')=='moderate' or 'warning' in anomalies.values() else 'RENDAH')
    signature={'anomaly':anomalies,'risks':risk_levels,'overall':overall.get('risk_level'),
               'winner':winner,'trends':trends,'quality':quality,'policy':policy.get('version'),
               'crossings':{p:at_horizon(payload,'risk',p,horizon).get('indicator_state') for p in NAMES}}
    changes={p:facts[f'forecast_{p}']['values']['predicted_value']-facts[f'forecast_{p}']['values']['current_value']
             for p in NAMES if f'forecast_{p}' in facts}
    species=payload.get('fish_species')
    species=species if isinstance(species,str) and len(species)<=48 and species.replace(' ','').isalpha() else None
    return {'facts':facts,'checks':checks,'causes':causes,'limitations':list(dict.fromkeys(limitations)),
            'priority':priority,'disagreements':disagreements,'signature':signature,'changes':changes,
            'species':species,'date':payload.get('observed_at'),'issued':payload.get('inference_at'),
            'curves':context_curves,'history_rows':rows,'fresh':fresh,'horizon_minutes':horizon}


def provider_input(evidence):
    return {'context':{'pool':'kolam terpilih','mode':'ringkasan pengukuran dan proyeksi',
                      'fish_species':evidence['species'],'observed_at':evidence['date'],
                      'inferred_at':evidence['issued'],'history_rows':evidence['history_rows'],
                      'fresh':evidence['fresh'],'horizon_minutes':evidence['horizon_minutes']},
            'facts':list(evidence['facts'].values()),'trajectory':evidence['curves'],
            'checks':{k:CHECKS[k] for k in evidence['checks']},'limitations':evidence['limitations']}


def render(evidence, prediction, *, plan=None, model=None, provider_status=None):
    facts=evidence['facts']
    if plan:
        for ids,domain,max_count in ((plan.anomaly_ids,'anomaly',4),(plan.forecast_ids,'forecast',4),
                                     (plan.risk_ids,'risk',5),(plan.check_ids,'check',3)):
            if len(ids)>max_count or len(set(ids))!=len(ids) or any(
                    identifier not in evidence['checks'] if domain=='check' else
                    identifier not in facts or facts[identifier]['domain']!=domain for identifier in ids):
                raise ValueError('Unsupported insight selection')
        if plan.focus_id not in facts:
            raise ValueError('Unsupported focus')

    def choose(domain, choices=()):
        return [facts[key] for key in choices] if choices else [r for r in facts.values() if r['domain']==domain]

    anomalies=choose('anomaly',plan.anomaly_ids if plan else ())
    forecasts=choose('forecast',plan.forecast_ids if plan else ())
    risks=choose('risk',plan.risk_ids if plan else ())
    important=[f for f in facts.values() if f['domain']=='risk' and (
        f['id']=='risk_overall' or f['values'].get('risk_level')=='high' or f['values'].get('active_violation'))]
    risks=list({f['id']:f for f in [*important,*risks]}.values())
    if evidence['disagreements']:
        focus=facts['limitation_configuration']
    elif not evidence['fresh']:
        focus=None
    else:
        focus=facts[plan.focus_id] if plan else next(iter(important or anomalies or forecasts or list(facts.values())),None)
    primary=facts.get('risk_overall',{}).get('values',{}).get('highest_contributing_parameter')
    order=list(dict.fromkeys([*(plan.check_ids if plan else []),*evidence['checks']]))
    required_checks=[k for k in ('config','timing','compare') if k in evidence['checks']]
    order=list(dict.fromkeys(required_checks+order))[:3]
    summary='Bacaan terakhir sudah kedaluwarsa. Periksa apakah sensor masih mengirim data.' if not evidence['fresh'] else (focus['text'] if focus else 'Data kolam belum mencukupi untuk analisis.')
    if focus and important and focus['id']!=important[0]['id'] and not evidence['disagreements']:
        summary+=' '+important[0]['text']
    return {'overall_summary':summary,'current_condition':choose('current'),'anomaly_insight':anomalies,
            'forecasting_insight':forecasts,'risk_insight':risks,
            'main_contributors':[primary] if primary in NAMES and not evidence['disagreements'] else [],
            'possible_causes':evidence['causes'],
            'recommended_checks':[{'text':CHECKS[k],'evidence_ids':evidence['checks'][k]} for k in order],
            'priority_level':evidence['priority'],'data_limitations':evidence['limitations'],
            'supporting_evidence':list(facts.values()),'source_prediction_id':prediction['id'],
            'generated_at':utc(),'data_observed_at':evidence['date'],'inference_at':evidence['issued'],
            'llm_model_version':model,'source':'openai' if plan else 'deterministic',
            'provider_status':provider_status,'pool_id':prediction['pool'],'lane':prediction['lane'],
            'horizon_minutes':evidence['horizon_minutes'],'model_versions':prediction['payload'].get('model_versions',{}),
            'policy_version':prediction['payload'].get('risk_policy',{}).get('version')}
