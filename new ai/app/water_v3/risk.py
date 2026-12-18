"""Research-only risk rules, joint onset labels and chronological model selection."""
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.water_v2.data import HORIZONS, PARAMETERS, outside
from app.water_v2.optimization import columns_for, values
from app.water_v2.risk_v21 import logit, metrics, stats, target as single_target


def registry(train, previous):
    p = {k:dict(v) for k,v in previous['research_thresholds'].items()}
    for name,unit in [('tds','ppm'),('turbidity','NTU')]:
        p[name] = {'minimum':None,'maximum':float(train[name].quantile(.95)), 'unit':unit,
                   'context':'catfish_control historical training distribution, one-sided 95th percentile',
                   'species':'stock strain at this pond not verified','approval':'RESEARCH_ONLY_UNAPPROVED',
                   'kind':'SITE_EMPIRICAL_EXCURSION','source':'TRAIN_ONLY_DATA_CONTROL',
                   'limitations':'Distributional excursion, not an aquaculture safety threshold'}
    p['temperature']['unit']='°C'
    for key in ('ph','temperature'):
        p[key]['kind']='LITERATURE_RESEARCH_RANGE'
    return p


def target(clean, parameter, h, base, cfg):
    ranges = cfg['research_thresholds']
    if parameter != 'overall':
        return single_target(clean,parameter,ranges[parameter],h,base,cfg)
    candidates = {p:single_target(clean,p,ranges[p],h,base,cfg) for p in PARAMETERS}
    all_labels = pd.concat({p:x[0] for p,x in candidates.items()},axis=1)
    active = pd.concat([outside(clean[p],ranges[p]) | clean[p].isna() for p in PARAMETERS],axis=1).any(axis=1)
    positive = all_labels.eq(1).any(axis=1) & ~active
    negative = all_labels.eq(0).all(axis=1) & ~active
    labels = pd.Series(np.select([positive,negative],[1.,0.],default=np.nan),index=clean.index)
    all_onsets = pd.concat({p:v[1] for p,v in candidates.items()},axis=1)
    linked = all_onsets.reindex(labels.index[labels.eq(1)]).min(axis=1)
    # Combine overlapping/nearby observed episode clusters across parameters.
    intervals = sorted((a,b) for x in candidates.values() for a,b in x[3])
    close = pd.Timedelta(minutes=cfg['risk_feasibility']['episode_merge_minutes'])
    clusters = []
    for start,end in intervals:
        if clusters and start <= clusters[-1][1]+close:
            clusters[-1][1] = max(end,clusters[-1][1])
        else:
            clusters.append([start,end])
    starts = pd.DatetimeIndex([a for a,_ in clusters],tz='UTC')
    episodes = pd.Series(starts.searchsorted(pd.DatetimeIndex(linked),side='right')-1,index=linked.index,dtype=int)
    return labels,linked,episodes,clusters


def endpoint_rule(p, limits, x, h, forecasts):
    current = x[p].to_numpy()
    lower = limits.get('minimum')
    upper = limits.get('maximum')
    margin = np.full(len(x),np.inf)
    if lower is not None:
        margin = np.minimum(margin,current-lower)
    if upper is not None:
        margin = np.minimum(margin,upper-current)
    scale = limits.get('scale',abs(upper-lower) if lower is not None and upper is not None else abs(upper or lower or 1)*.1)
    proximity = np.clip(1-margin/max(scale,1e-6),0,1)
    trend = current + h*x[f'{p}_slope30'].fillna(0).to_numpy()
    # Fixed candidate C2 evaluates the available intermediate grid, not a complete continuous path.
    intermediate = [values(forecasts[f'{p}:{s}'],x) for s in HORIZONS if s<=h]
    below_or_above = lambda y: ((y<lower) if lower is not None else np.zeros(len(x),bool)) | ((y>upper) if upper is not None else np.zeros(len(x),bool))
    return proximity,np.asarray(below_or_above(trend),dtype=float),np.any([below_or_above(z) for z in intermediate],axis=0)


def baselines(spec,x,forecasts):
    scores = [endpoint_rule(p,l,x,spec['horizon'],forecasts) for p,l in spec['ranges'].items()]
    return {'historical_rate':np.full(len(x),spec['train_rate']),
            'proximity_rule':np.max([s[0] for s in scores],axis=0),
            'trend_rule':np.max([s[1] for s in scores],axis=0),
            'forecast_grid_rule':np.max([s[2] for s in scores],axis=0).astype(float)}


def risk_scores(spec,x,forecasts):
    if spec['model'] is None:
        scores = baselines(spec,x,forecasts)[spec['algorithm']]
    else:
        scores = spec['model'].predict_proba(x[spec['features']])[:,1]
        if spec.get('sigmoid') is not None:
            scores = spec['sigmoid'].predict_proba(logit(scores))[:,1]
    return scores,scores>=spec['cutoff']


def develop(clean,features,base,cfg,forecasts):
    models,report = {},[]
    for p in (*PARAMETERS,'overall'):
        for h in HORIZONS:
            key = f'{p}:{h}'
            ranges = cfg['research_thresholds'] if p=='overall' else {p:cfg['research_thresholds'][p]}
            streams = {k:(b.loc[pd.Timestamp(base['regime_split_utc']):] if p in {'ph','overall'} else b) for k,b in clean.items()}
            windows = {k:target(b,p,h,base,cfg) for k,b in streams.items()}
            y = {k:ds[0].where(features[k].loc[ds[0].index,'warm']).dropna() for k,ds in windows.items()}
            counts = {k:int(windows[k][2].reindex(v[v.eq(1)].index).nunique()) for k,v in y.items()}
            row = {'parameter':p,'horizon':h,'status':'insufficient_data','algorithm':None,'threshold_policy':cfg['risk_registry_version'],
                   'ranges':ranges,'eligible_event_clusters':counts,'windows':{k:stats(v[0],v[2],v[3]) for k,v in windows.items()}}
            report.append(row)
            gates = cfg['risk_feasibility']
            if (counts['train']<gates['min_train_episodes'] or counts['selection']<gates['min_partition_episodes'] or
                    min(int(y['train'].eq(i).sum()) for i in (0,1))<gates['min_rows_per_class'] or y['selection'].nunique()<2):
                row['reason']='INSUFFICIENT_DISTINCT_TRAIN_OR_SELECTION_EPISODES'
                continue
            cols = columns_for(features['train'],p,tds='none' if p in {'ph','temperature','turbidity'} else 'history')
            yt,yv,yc = (y[k] for k in ('train','selection','calibration'))
            tx,vx,cx = (features[k].loc[y[k].index] for k in ('train','selection','calibration'))
            seed = {'parameter':p,'horizon':h,'ranges':ranges,'features':cols,'train_rate':float(yt.mean())}
            rules = baselines(seed,vx,forecasts)
            model_results = {name:(None,v) for name,v in rules.items()}
            episode = windows['train'][2].reindex(yt.index)
            size = episode.map(episode.value_counts())
            weight = np.where(yt.eq(1),size.dropna().median()/size.fillna(1),1.)
            for name,model in [('logistic',LogisticRegression(C=.25,class_weight='balanced',max_iter=600)),
                               ('random_forest',RandomForestClassifier(max_depth=6,min_samples_leaf=20,n_estimators=100,class_weight='balanced',random_state=42,n_jobs=2))]:
                fit = make_pipeline(SimpleImputer(keep_empty_features=True),StandardScaler(),model)
                fit.fit(tx[cols],yt,**{f'{type(model).__name__.lower()}__sample_weight':weight})
                model_results[name] = (fit,fit.predict_proba(vx[cols])[:,1])
            comparison = {n:float(average_precision_score(yv,v)) for n,(_,v) in model_results.items()}
            choice = max(comparison,key=comparison.get)
            fitted,selection = model_results[choice]
            cutoff = float(max(np.linspace(.05,.95,19),key=lambda t:f1_score(yv,selection>=t,zero_division=0)))
            sigmoid = None
            if fitted is not None and counts['calibration']>=gates['min_reportable_calibration_episodes'] and yc.nunique()==2:
                sigmoid = LogisticRegression(C=1.).fit(logit(fitted.predict_proba(cx[cols])[:,1]),yc)
                cutoff = float(sigmoid.predict_proba(logit(np.array([cutoff])))[:,1][0])
            calibration = 'RULE_SCORE' if fitted is None else 'EXPERIMENTAL_SIGMOID' if sigmoid else 'RAW_SCORE_NOT_CALIBRATED'
            models[key] = {**seed,'model':fitted,'sigmoid':sigmoid,'cutoff':cutoff,'algorithm':choice,'calibration_status':calibration}
            row.update(status='experimental',algorithm=choice,selection_pr_auc=comparison,calibration_status=calibration,
                       classifier_comparison={k:v for k,v in comparison.items() if k in {'logistic','random_forest'}})
    return models, report


def benchmark(clean,features,bundle):
    cfg = bundle['optimized_policy']
    rows = []
    for p in (*PARAMETERS,'overall'):
        for h in HORIZONS:
            labels,onsets,ids,clusters = target(clean,p,h,bundle['policy'],cfg)
            y = labels.where(features.warm).dropna()
            spec = bundle['risk'].get(f'{p}:{h}')
            row = {'parameter':p,'horizon':h,'status':'experimental' if spec else 'insufficient_data',
                   'algorithm':spec['algorithm'] if spec else None,'feasibility':stats(labels,ids,clusters),'metrics':None,
                   'threshold_policy':cfg['risk_registry_version'],'calibration_status':spec['calibration_status'] if spec else None}
            if spec and len(y):
                x = features.loc[y.index]
                scores,_ = risk_scores(spec,x,bundle['forecasts'])
                eligible_ids = ids.reindex(y.index).dropna()
                row['metrics'] = metrics(y,scores,spec['cutoff'],onsets,eligible_ids)
                row['baselines'] = {name:metrics(y,val,.5,onsets,eligible_ids) for name,val in baselines(spec,x,bundle['forecasts']).items()}
                row['raw_brier_diagnostic'] = row['metrics']['brier'] if spec['model'] is not None else None
                if spec['calibration_status']!='EXPERIMENTAL_SIGMOID':
                    row['metrics']['brier']=None
                for name,val in row['baselines'].items():
                    if name!='historical_rate':
                        val['brier'],val['reliability']=None,None
            rows.append(row)
    return rows
