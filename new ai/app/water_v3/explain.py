"""Produce explanations from measured evidence and model outputs."""
import math

import pandas as pd

from app.water_v2.data import HORIZONS, PARAMETERS
from .model import UNITS

NAMES = {'ph':'pH', 'temperature':'Suhu', 'turbidity':'Kekeruhan', 'tds':'TDS'}
REASONS = {
    'sudden_increase': ('SUDDEN_SPIKE','Periksa ulang bacaan terakhir dan riwayat sensor.'),
    'sudden_decrease': ('SUDDEN_DROP','Bandingkan bacaan terakhir dengan pengukuran pembanding.'),
    'unusual_temporal': ('HISTORICAL_DEVIATION','Periksa perubahan pada histori terkini dan pengukuran pembanding.'),
    'suspected_flatline': ('STUCK_SENSOR','Periksa apakah sensor masih memperbarui pembacaan.'),
    'invalid_measurement': ('INVALID_SENSOR_VALUE','Periksa satuan, kode error, dan sambungan perangkat.'),
    'missing_measurement': ('MISSING_DATA','Periksa kiriman terakhir dan kelengkapan field sensor.'),
    'operational_violation': ('OPERATIONAL_THRESHOLD_VIOLATION','Tinjau bacaan dan ambang yang digunakan.'),
}


def finite(value):
    return float(value) if value is not None and math.isfinite(value) else None


def status_evidence(clean, p, anomaly, overall, bundle, issued):
    series = clean[p]
    current = finite(series.iloc[-1])
    previous = finite(series.iloc[-2]) if len(series)>=2 else None
    timestamp = series.index[-1]
    seconds = (timestamp-series.index[-2]).total_seconds() if len(series)>=2 else None
    change = current-previous if current is not None and previous is not None else None
    prior = series.shift().rolling('30min',min_periods=6).median()
    delta = series-prior
    recent = series.loc[timestamp-pd.Timedelta(minutes=30):].dropna()
    earlier = series.loc[(series.index<timestamp-pd.Timedelta(minutes=30)) &
                         (series.index>=timestamp-pd.Timedelta(minutes=60))].dropna()
    local_range = float(recent.max()-recent.min()) if len(recent)>=3 else None
    earlier_range = float(earlier.max()-earlier.min()) if len(earlier)>=3 else None
    historical_floor = (bundle.get('anomaly') or {}).get('floors', {}).get(p)
    mad = finite(delta.abs().shift().rolling('60min',min_periods=12).median().iloc[-1])
    scale = max(mad*1.4826,historical_floor) if mad is not None and historical_floor else None
    robust_z = finite(delta.iloc[-1]/scale) if scale else None
    same = (series.eq(current)).to_numpy()[::-1].cumprod().sum() if current is not None else 0
    stuck_for = (timestamp-series.index[-same]).total_seconds()/60 if same else None
    values = {
        'current_value':current,'previous_value':previous,'elapsed_seconds':seconds,
        'absolute_change':abs(change) if change is not None else None,'signed_change':change,
        'percent_change':100*change/abs(previous) if change is not None and previous else None,
        'change_per_minute':60*change/seconds if change is not None and seconds else None,
        'historical_median_30m_before_current':finite(prior.iloc[-1]),
        'deviation_from_reference':finite(delta.iloc[-1]),'robust_z':robust_z,
        'recent_range_30m':local_range,'previous_range_30m':earlier_range,
        'recent_std_30m':finite(recent.std()),'flatline_minutes':stuck_for,
        'history_rows':len(series),'history_minutes':(timestamp-series.index[0]).total_seconds()/60,
        'observation_age_seconds':(issued-timestamp).total_seconds(),
        'minimum_history_minutes':bundle['policy']['minimum_history_minutes'],
    }
    quality=anomaly['data_quality']
    reasons=[]
    checks=[]

    def add(code, keys, check=None):
        reasons.append({'code':code,'evidence':{k:values[k] for k in keys}})
        if check:
            checks.append(check)

    if quality=='STALE':
        add('STALE_DATA',('observation_age_seconds','history_rows'),'Periksa waktu kirim dan koneksi perangkat.')
    else:
        for legacy in anomaly['reason_codes']:
            if legacy in REASONS:
                code,check=REASONS[legacy]
                fields={'STUCK_SENSOR':('current_value','flatline_minutes','recent_range_30m'),
                        'INVALID_SENSOR_VALUE':('history_rows','observation_age_seconds'),
                        'MISSING_DATA':('history_rows','observation_age_seconds')}.get(
                            code,('current_value','previous_value','elapsed_seconds','signed_change','deviation_from_reference'))
                add(code,fields,check)
        if any(r['code'] in ('SUDDEN_SPIKE','SUDDEN_DROP') for r in reasons) and values['change_per_minute'] is not None:
            add('ABNORMAL_RATE_OF_CHANGE',('change_per_minute','elapsed_seconds'))
        if quality=='VALID' and historical_floor and local_range is not None and earlier_range is not None:
            limit=max(6*historical_floor,3*earlier_range)
            values['fluctuation_review_range']=limit
            if local_range>limit:
                add('EXCESSIVE_FLUCTUATION',('recent_range_30m','previous_range_30m','fluctuation_review_range'),
                    'Periksa kestabilan pembacaan pada 30 menit terakhir.')
        if quality=='VALID' and historical_floor and current is not None:
            reference=earlier.median()
            spread=max(float((earlier-reference).abs().median())*1.4826,historical_floor) if len(earlier)>=6 else None
            if spread:
                tail=series.loc[timestamp-pd.Timedelta(minutes=30):]
                direction=1 if current>=reference else -1
                consecutive=((tail-reference)*direction>6*spread).to_numpy()[::-1].cumprod().sum()
                span=(timestamp-tail.index[-consecutive]).total_seconds()/60 if consecutive else None
                if consecutive>=3 and span>=5:
                    values.update(sustained_minutes=span,sustained_readings=int(consecutive),
                                  sustained_reference=float(reference),sustained_deviation_limit=6*spread)
                    add('SUSTAINED_ABNORMAL_PATTERN',('sustained_minutes','sustained_readings','sustained_reference',
                        'sustained_deviation_limit'),'Bandingkan pola ini dengan pengukuran pembanding selama periode yang sama.')
        if quality=='VALID' and overall['reason_codes'].get('multivariate'):
            values['multivariate_score']=overall['score']
            add('MULTIVARIATE_DEVIATION',('multivariate_score','history_rows'),
                'Bandingkan waktu perubahan antarparameter.')
        if quality=='VALID' and not reasons:
            if values['history_minutes']<values['minimum_history_minutes']:
                add('INSUFFICIENT_HISTORY',('history_minutes','minimum_history_minutes','history_rows'))
            else:
                add('NORMAL_SENSOR_PATTERN',('current_value','previous_value','history_minutes'))
        if quality=='INVALID' or any(r['code']=='STUCK_SENSOR' for r in reasons):
            add('POSSIBLE_SENSOR_FAULT',('flatline_minutes','history_rows','observation_age_seconds'))

    if quality=='VALID' and anomaly['status']=='normal' and any(
            r['code'] in ('EXCESSIVE_FLUCTUATION','SUSTAINED_ABNORMAL_PATTERN','MULTIVARIATE_DEVIATION') for r in reasons):
        anomaly['status']='warning'
    anomaly['reason_codes'].extend(r['code'].lower() for r in reasons
                                   if r['code'] in ('EXCESSIVE_FLUCTUATION','SUSTAINED_ABNORMAL_PATTERN'))
    peers = {}
    for q in PARAMETERS:
        if q!=p:
            v=clean[q]
            last=finite(v.iloc[-1])
            before=finite(v.iloc[-2]) if len(v)>1 else None
            peers[q]={'current':last,'unit':UNITS[q],'change_over_same_interval':last-before
                      if last is not None and before is not None else None}
    if quality!='VALID':
        narrative=f'{NAMES[p]} memerlukan pemeriksaan data. Status pembacaan {quality.lower()}.'
    elif change is not None:
        direction='naik' if change>0 else 'turun' if change<0 else 'tetap'
        narrative=f'{NAMES[p]} {direction} dari {previous:.5g} ke {current:.5g} {UNITS[p]} dalam {seconds/60:.3g} menit.'
    else:
        narrative=f'Bacaan terakhir {NAMES[p]} {current:.5g} {UNITS[p]}. Histori perubahan masih terbatas.'
    descriptions = {
        'SUDDEN_SPIKE':'Detektor menandai lonjakan pada pembacaan terakhir.',
        'SUDDEN_DROP':'Detektor menandai penurunan mendadak pada pembacaan terakhir.',
        'HISTORICAL_DEVIATION':'Bacaan menyimpang dari pola historis terkini.',
        'SUSTAINED_ABNORMAL_PATTERN':f'Deviasi bertahan selama {values.get("sustained_minutes",0):.1f} menit.',
        'EXCESSIVE_FLUCTUATION':'Rentang 30 menit melampaui batas peninjauan terhadap periode sebelumnya.',
        'MULTIVARIATE_DEVIATION':'Kedua model Isolation Forest menandai pola gabungan pada waktu ini.',
        'STUCK_SENSOR':f'Nilai tetap selama {stuck_for or 0:.1f} menit ketika parameter lain berubah.',
        'INSUFFICIENT_HISTORY':'Konteks historis lengkap belum tersedia.',
        'NORMAL_SENSOR_PATTERN':'Detektor tidak menemukan pola yang perlu ditinjau dalam histori tersedia.',
    }
    narrative+=''.join(' '+descriptions[r['code']] for r in reasons if r['code'] in descriptions)
    anomaly.update(current_value=current,previous_value=previous,observed_at=timestamp.isoformat(),
                   model_version=bundle['version'],anomaly_score=abs(robust_z) if robust_z is not None and quality=='VALID' else None,
                   anomaly_score_type='absolute_robust_z' if robust_z is not None and quality=='VALID' else None,
                   severity='data_quality' if quality!='VALID' else 'review' if anomaly['status']!='normal' else 'none',
                   anomaly_type=next((r['code'] for r in reasons),None),explanation=narrative,
                   explanation_reason_codes=[r['code'] for r in reasons],reason_evidence=reasons,numerical_evidence=values,
                   related_sensor_patterns=peers,recommended_checks=list(dict.fromkeys(checks)),
                   possible_causes=[{'hypothesis':'Pembacaan mungkin tidak diperbarui atau mengalami masalah validitas.',
                                     'basis':'POSSIBLE_SENSOR_FAULT','confirmation':'unverified'}]
                       if any(r['code']=='POSSIBLE_SENSOR_FAULT' for r in reasons) else [],
                   confirmed_causes=[])


def forecast_evidence(result, anomaly, rule):
    p=result['parameter']
    evidence=anomaly['numerical_evidence']
    current=result['current_value']
    if rule:
        result['threshold']={k:rule[k] for k in ('minimum','maximum','margin','unit','source','approval')}
    summaries={}
    for h in HORIZONS:
        path=[r for r in result['points'] if r['horizon_minutes']<=h and r['predicted_value'] is not None]
        target=next((r for r in path if r['horizon_minutes']==h),None)
        crossing=next((r for r in path if rule and (
            (rule['minimum'] is not None and r['predicted_value']<rule['minimum']) or
            (rule['maximum'] is not None and r['predicted_value']>rule['maximum']))),None)
        change=target['expected_change'] if target else None
        direction=None if change is None else 'stable' if abs(change)<1e-9 else 'increasing' if change>0 else 'decreasing'
        spread=evidence['recent_range_30m']
        strength=abs(change)/spread if change is not None and spread else None
        verb={'stable':'tetap','increasing':'naik','decreasing':'turun'}.get(direction)
        summary=(f'{NAMES[p]} diprakirakan {verb}'
                 f' dari {current:.5g} menjadi {target["predicted_value"]:.5g} {UNITS[p]} dalam {h} menit.'
                 if target else f'Prakiraan {NAMES[p]} pada +{h} menit belum tersedia.')
        if crossing:
            summary+=f' Titik prakiraan pertama di luar ambang riset ada pada +{crossing["horizon_minutes"]} menit.'
        summaries[str(h)]={'method':target['method'] if target else None,'trend_direction':direction,
                          'predicted_change':change,'trend_strength_relative_to_recent_range':strength,
                          'estimated_crossing':{k:crossing[k] for k in ('horizon_minutes','target_at_utc','predicted_value')}
                                               if crossing else None,
                          'explanation':summary,
                          'supporting_evidence':{'history_minutes':evidence['history_minutes'],
                          'recent_range_30m':spread,'last_observed_rate_per_minute':evidence['change_per_minute'],
                          'model_feature_attribution':None,'available_points':len(path)}}
    result['summaries']=summaries
