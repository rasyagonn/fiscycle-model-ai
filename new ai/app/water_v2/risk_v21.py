"""Experimental, chronologically evaluated onset classifiers and comparisons."""
import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score,brier_score_loss,confusion_matrix,
                             f1_score,precision_score,recall_score,roc_auc_score)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .data import HORIZONS, PARAMETERS
from .optimization import columns_for, values
from .risk import parameter_labels


def target(clean, p, limits, h, previous, config):
    labels, episodes = parameter_labels(clean,p,limits,h,previous)
    starts = pd.DatetimeIndex([pd.Timestamp(row['onset']) for row in episodes],tz='UTC')
    cluster_ids = []
    clusters = []
    close = pd.Timedelta(minutes=config['risk_feasibility']['episode_merge_minutes'])
    for item in episodes:
        start,end = pd.Timestamp(item['onset']),pd.Timestamp(item['last_violation'])
        if not clusters or start-clusters[-1][-1]>close:
            clusters.append([start,end])
        else:
            clusters[-1][-1] = max(end,clusters[-1][-1])
        cluster_ids.append(len(clusters)-1)
    positive = labels.index[labels.eq(1)]
    linked = starts.searchsorted(positive,side='right')
    assert len(positive)==0 or (linked<len(starts)).all()
    at = pd.Series(starts[linked],index=positive)
    ids = pd.Series(np.asarray(cluster_ids,dtype=int)[linked],index=positive,dtype=int)
    return labels, at, ids, clusters


def stats(labels, episodes, clusters):
    return dict(positive=int(labels.eq(1).sum()),negative=int(labels.eq(0).sum()),unknown=int(labels.isna().sum()),
                positive_ratio=float(labels.dropna().mean()) if labels.notna().any() else None,
                independent_episode_clusters=int(episodes.nunique()),
                clusters_total=len(clusters), episode_durations_minutes=[(b-a).total_seconds()/60 for a,b in clusters],
                calendar_days=int(labels.index.tz_convert('Asia/Jakarta').normalize().nunique()))


def metrics(y, probabilities, threshold, onsets, ids):
    warning = np.asarray(probabilities) >= threshold
    actual = y.astype(int)
    has_both = actual.nunique()==2
    true_warn = actual.index[warning & actual.eq(1).to_numpy()]
    detected = ids.reindex(true_warn).dropna().unique()
    lead = ((onsets.reindex(true_warn)-true_warn.to_series()).dt.total_seconds()/60).dropna()
    lead = lead.groupby(ids.reindex(true_warn)).max() if len(lead) else lead
    negative_warn = pd.Series(warning & actual.eq(0).to_numpy(),index=actual.index)
    block = actual.index.to_series().diff().gt(pd.Timedelta(minutes=10))
    false_episodes = int((negative_warn & (~negative_warn.shift(fill_value=False) | block)).sum())
    days = actual.index.tz_convert('Asia/Jakarta').normalize().nunique()
    calibration = calibration_curve(actual,probabilities,n_bins=5,strategy='quantile') if has_both else None
    return dict(precision=precision_score(actual,warning,zero_division=0),recall=recall_score(actual,warning,zero_division=0),
                f1=f1_score(actual,warning,zero_division=0),pr_auc=average_precision_score(actual,probabilities) if has_both else None,
                roc_auc=roc_auc_score(actual,probabilities) if has_both else None,brier=brier_score_loss(actual,probabilities),
                confusion_matrix=confusion_matrix(actual,warning,labels=[0,1]).tolist(),
                false_alert_episodes_per_observed_day=false_episodes/days if days else None,
                independent_events=int(ids.nunique()), event_recall=len(detected)/ids.nunique() if ids.nunique() else None,
                maximum_lead_by_detected_event_minutes=lead.tolist(),median_lead_minutes=float(lead.median()) if len(lead) else None,
                reliability={'observed':calibration[0].tolist(),'predicted':calibration[1].tolist()} if calibration else None)


def prob(spec, frame):
    raw = spec['model'].predict_proba(frame[spec['features']])[:,1]
    return spec['sigmoid'].predict_proba(logit(raw))[:,1] if spec['sigmoid'] is not None else raw


def logit(p):
    p = np.clip(p,1e-6,1-1e-6)
    return np.log(p/(1-p)).reshape(-1,1)


def rule_scores(spec, frame, forecasts):
    limits,h,p = spec['limits'],spec['horizon'],spec['parameter']
    lo,hi = limits['minimum'],limits['maximum']
    current = frame[p].to_numpy()
    slope = frame[f'{p}_slope30'].fillna(0).to_numpy()
    intermediate = [values(forecasts[f'{p}:{step}'],frame) for step in HORIZONS if step<=h]
    warning = np.any([(y<lo)|(y>hi) for y in intermediate],axis=0)
    return {'historical_rate':np.full(len(frame),spec['train_rate']),
            'proximity_rule':np.clip(1-np.minimum(current-lo,hi-current)/(hi-lo),0,1),
            'trend_crossing_rule':((current+h*slope<lo)|(current+h*slope>hi)).astype(float),
            'model_b_grid_warning':warning.astype(float)}


def develop_risk(clean, features, p0, config, forecasts):
    models, report = {}, []
    gate = config['risk_feasibility']
    regime = pd.Timestamp(p0['regime_split_utc'])
    for p in (*PARAMETERS,'overall'):
        limits = config['research_thresholds'].get(p)
        for h in HORIZONS:
            key = f'{p}:{h}'
            row = {'parameter':p,'horizon':h,'threshold':limits,'status':'unavailable'}
            report.append(row)
            if not limits:
                row['reason'] = 'FULL_FOUR_PARAMETER_EVENT_UNAVAILABLE' if p=='overall' else 'UNIT_OR_THRESHOLD_UNCONFIRMED'
                row['splits'] = {name:{'positive':None,'negative':None,'unknown':len(data),'independent_episode_clusters':None}
                                 for name,data in clean.items()}
                continue
            slices = {name:data.loc[regime:] if p=='ph' else data for name,data in clean.items()}
            windows = {name:target(data,p,limits,h,p0,config) for name,data in slices.items()}
            row['splits'] = {name:stats(x[0],x[2],x[3]) for name,x in windows.items()}
            row['status'] = 'insufficient_data'
            # Eligible windows require known outcomes, warm history and independent event clusters.
            eligible = {s:v[0].where(features[s].loc[v[0].index,'warm']).dropna() for s,v in windows.items()}
            coverage = {s:windows[s][2].reindex(y[y.eq(1)].index).dropna().nunique() for s,y in eligible.items()}
            row['eligible_episode_clusters'] = coverage
            if (coverage['train']<gate['min_train_episodes'] or coverage['selection']<gate['min_partition_episodes']
                    or min(int(eligible['train'].eq(k).sum()) for k in (0,1))<gate['min_rows_per_class']):
                row['reason'] = 'INSUFFICIENT_DISTINCT_TRAIN_OR_SELECTION_EVENTS'
                continue
            cols = columns_for(features['train'],p,tds='none')
            y_train,y_val,y_cal = (eligible[k] for k in ('train','selection','calibration'))
            x_train,x_val,x_cal = (features[k].loc[y.index,cols] for k,y in zip(('train','selection','calibration'),(y_train,y_val,y_cal),strict=True))
            episode_id = windows['train'][2].reindex(y_train.index)
            sizes = episode_id.map(episode_id.value_counts())
            weighting = np.where(y_train.eq(1),sizes.dropna().median()/sizes.fillna(1),1.)
            comparisons = {}
            fitted = {}
            for name in ('historical_rate','logistic','random_forest'):
                if name == 'historical_rate':
                    prediction = np.full(len(y_val),y_train.mean())
                else:
                    clf = (LogisticRegression(C=.25,class_weight='balanced',max_iter=600) if name=='logistic' else
                           RandomForestClassifier(max_depth=6,min_samples_leaf=20,n_estimators=100,class_weight='balanced',n_jobs=2,random_state=42))
                    model = make_pipeline(SimpleImputer(keep_empty_features=True),StandardScaler(),clf)
                    model.fit(x_train,y_train,**{f'{type(clf).__name__.lower()}__sample_weight':weighting})
                    prediction = model.predict_proba(x_val)[:,1]
                    fitted[name] = model,prediction
                comparisons[name] = float(average_precision_score(y_val,prediction))
            chosen = max(fitted,key=lambda name:comparisons[name])
            model,val = fitted[chosen]
            cutoff = max(np.linspace(.1,.9,17),key=lambda t:f1_score(y_val,val>=t,zero_division=0))
            sigmoid = None
            if coverage['calibration']>=gate['min_reportable_calibration_episodes'] and y_cal.nunique()==2:
                sigmoid = LogisticRegression(C=1.).fit(logit(model.predict_proba(x_cal)[:,1]),y_cal)
                cutoff = sigmoid.predict_proba(logit(np.array([cutoff])))[:,1][0]
            spec = dict(parameter=p,horizon=h,algorithm=chosen,features=cols,model=model,sigmoid=sigmoid,
                        cutoff=float(cutoff),limits=limits,train_rate=float(y_train.mean()),
                        status='experimental',probability_status='EXPERIMENTAL_SIGMOID' if sigmoid else 'RAW_SCORE_NOT_CALIBRATED')
            models[key] = spec
            row.update(status='experimental', algorithm=chosen, selection_pr_auc=comparisons,
                       probability_status=spec['probability_status'])
            rule = rule_scores(spec,features['selection'].loc[y_val.index],forecasts)
            row['selection_rule_average_precision'] = {n:float(average_precision_score(y_val,v)) for n,v in rule.items()}
    return models, report


def benchmark_risk(clean, features, p0, config, forecasts, risks):
    output = []
    for p in (*PARAMETERS,'overall'):
        limits = config['research_thresholds'].get(p)
        for h in HORIZONS:
            spec = risks.get(f'{p}:{h}')
            row = {'parameter':p,'horizon':h,'threshold':limits,'algorithm':spec['algorithm'] if spec else None,
                   'status':'experimental' if spec else 'insufficient_data' if limits else 'unavailable', 'metrics':None}
            output.append(row)
            if not limits:
                row['feasibility'] = {'positive':None,'negative':None,'unknown':len(clean),'independent_episode_clusters':None}
                continue
            labels,onsets,ids,clusters = target(clean,p,limits,h,p0,config)
            row['feasibility'] = stats(labels,ids,clusters)
            y = labels.where(features.warm).dropna()
            if len(y)==0 or not spec:
                continue
            x = features.loc[y.index]
            values_test = prob(spec,x)
            row['metrics'] = metrics(y,values_test,spec['cutoff'],onsets,ids.reindex(y.index).dropna())
            row['probability_status'] = spec['probability_status']
            row['baselines'] = {}
            for name,v in rule_scores(spec,x,forecasts).items():
                m = metrics(y,v,.5,onsets,ids.reindex(y.index).dropna())
                if name != 'historical_rate':
                    for field in ('brier','reliability'):
                        m[field] = None  # these outputs are rule scores, not probabilities
                row['baselines'][name] = m
    return output
