"""Chronological development, frozen observed benchmark and prospective evaluation."""
import argparse
import json
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import ElasticNet, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.water_v2.data import HORIZONS, PARAMETERS, engineer, forecast_pairs, prepare, read_policy
from app.water_v2 import events_v21, optimization, risk_v21
from water_v2_experiment import anomaly_report, audit, digest, interval_radius, metrics, source_data, split_data, versions, write_json

BASELINES = ('persistence','drift','median','ewma','seasonal')
LEARNED = ('ridge_direct','ridge_residual','ridge_shrunk','elastic_residual','hist_residual',
           'ridge_regime','ridge_recent','ridge_later','ridge_own')
TDS = ('none','current','lags','history','interaction')


def inputs(raw, previous):
    clean = prepare(raw,previous)
    base = engineer(clean,previous)
    return clean, base, optimization.enrich(clean,base,previous)


def fit(name, p, h, frame, pairs, tds='history'):
    spec = dict(parameter=p,horizon=h,kind=name,algorithm=name, model=None, features=[], residual=False, shrink=1.)
    if name in BASELINES:
        return spec
    x = frame.loc[pairs.index]
    if name=='ridge_later':
        use = x.regime_late.eq(1)
        if use.sum()<300:
            return None
        x,pairs = x.loc[use],pairs.loc[use]
    cols = optimization.columns_for(x,p,tds,regime=name=='ridge_regime')
    if name=='ridge_own':
        cols = [c for c in cols if c.startswith(p) or c.startswith('hour_') and p=='temperature']
    residual = name!='ridge_direct'
    y = pairs.actual-pairs.persistence if residual else pairs.actual
    if name=='hist_residual':
        model = HistGradientBoostingRegressor(loss='absolute_error',max_iter=60,max_leaf_nodes=12,min_samples_leaf=35,
                                              l2_regularization=5,early_stopping=False,random_state=42).fit(x[cols],y)
    else:
        estimator = ElasticNet(alpha=.008,l1_ratio=.4,max_iter=2500) if name=='elastic_residual' else Ridge(alpha=250 if name=='ridge_shrunk' else 40)
        model = make_pipeline(SimpleImputer(keep_empty_features=True),StandardScaler(),estimator)
        kwargs = {}
        if name=='ridge_recent':
            days = (pairs.index[-1]-pairs.index).total_seconds()/86400
            kwargs['ridge__sample_weight'] = np.exp2(-days/7)
        model.fit(x[cols],y,**kwargs)
    return {**spec,'model':model,'features':cols,'residual':residual,'shrink':.5 if name=='ridge_shrunk' else 1.}


def features_for(spec, folds, previous):
    p,h = spec
    return [(forecast_pairs(a,x,p,h,previous),forecast_pairs(b,y,p,h,previous)) for (a,_,x),(b,_,y) in folds]


def calibrate(spec, features, pairs, coverage):
    # Compare two radii on an ordered calibration tail, with a purge at its boundary.
    pivot = pairs.index[len(pairs)//2]
    left = pairs.loc[pairs.target_at<pivot]
    right = pairs.loc[pivot:]
    p = spec['parameter']
    volatility = features[f'{p}_std30'].fillna(0)
    positive = volatility.loc[left.index]
    floor = max(float(positive[positive.gt(0)].median()),1e-4) if positive.gt(0).any() else 1e-4
    scale = (1+volatility/floor).clip(1,3)
    residual = (pairs.actual-optimization.values(spec,features.loc[pairs.index])).abs()
    options = []
    for method in ('fixed','volatility_scaled'):
        divisor = pd.Series(1.,index=pairs.index) if method=='fixed' else scale.loc[pairs.index]
        q = interval_radius((residual/divisor).loc[left.index].to_numpy(),np.zeros(len(left)),coverage)
        if q is None or not len(right):
            continue
        outcome = float((residual.loc[right.index]<=q*divisor.loc[right.index]).mean())
        options.append(dict(method=method,calibration_tail_coverage=outcome,
                            tail_mean_width=float(2*q*divisor.loc[right.index].mean()),floor=floor,
                            radius=interval_radius((residual/divisor).to_numpy(),np.zeros(len(pairs)),coverage)))
    if not options:
        return None, []
    eligible = [x for x in options if x['calibration_tail_coverage']>=coverage-.03]
    chosen = min(eligible,key=lambda x:x['tail_mean_width']) if eligible else max(options,key=lambda x:x['calibration_tail_coverage'])
    return chosen,options


def score_option(name, p, h, tds, folds, paired, table):
    results = []
    for i,(((clean,_,a),(_,_,b)),(train,valid)) in enumerate(zip(folds,paired,strict=True)):
        model = fit(name,p,h,a,train,tds)
        if not model:
            continue
        x = b.loc[valid.index]
        m = metrics(valid,optimization.values(model,x))
        results.append(m)
        table.append(dict(parameter=p,horizon=h,fold=i+1,algorithm=name,tds_variant=tds,**m))
    return results


def develop(data_path, out, previous_dir):
    config, previous = optimization.policy(),read_policy()
    old = json.loads((previous_dir/'freeze.json').read_text(encoding='utf-8'))
    if old['sha256_source'] != digest(data_path):
        raise ValueError('Development requires the original verified dataset')
    raw = source_data(data_path)
    split = split_data(raw)
    train = split['train']
    c1,c2 = int(.62*len(train)),int(.80*len(train))
    dev = {name:inputs(split[name],previous) for name in ('train','selection','calibration')}
    audit(raw,train,dev['train'][0],out)
    folds = [(inputs(train.iloc[:c1],previous),inputs(train.iloc[c1:c2],previous)),
             (inputs(train.iloc[:c2],previous),inputs(train.iloc[c2:],previous)),
             (dev['train'],dev['selection'])]
    c0,_,x = dev['train']
    qa = {p:{'resolution_estimate':float(x.loc[x[f'{p}_diff'].abs()>1e-9,f'{p}_diff'].abs().quantile(.1)),
             'identical_runs_over_60min_rows':int(x[f'{p}_flat_minutes'].ge(60).sum()),
             'longest_run_minutes':float(x[f'{p}_flat_minutes'].max()),
             'missing_or_invalid':int(c0[p].isna().sum())} for p in PARAMETERS}
    write_json(out/'measurement_resolution.json',qa)
    anomalies = events_v21.fit_events(dev['train'][1],dev['selection'][1],previous,config)
    model_specs, rows, ablations, calibration_records = {}, [], [], []
    criterion = config['forecast_selection']
    for p in PARAMETERS:
        for h in HORIZONS:
            print(f'Validate {p} +{h}m',flush=True)
            paired = features_for((p,h),folds,previous)
            candidates = [(name,'history') for name in (*BASELINES,*LEARNED)]
            if p!='tds':
                candidates += [('ridge_residual',v) for v in TDS if v!='history']
                candidates += [(name,'none') for name in LEARNED if name not in ('ridge_residual','ridge_own')]
            results = {}
            for name,tds in candidates:
                table = ablations if name=='ridge_residual' else rows
                result = score_option(name,p,h,tds,folds,paired,table)
                if len(result)==len(folds) and all(x['skill_pct'] is not None for x in result):
                    scores = [x['skill_pct']/100 for x in result]
                    results[name,tds] = (float(np.mean(scores)),sum(s>0 for s in scores),scores[-1])
            ridge = {(n,t):metric for (n,t),metric in results.items() if n=='ridge_residual'}
            best_tds = max(ridge,key=lambda k:ridge[k][0])[1]
            available = {k:m for k,m in results.items() if k[0]=='persistence' or (
                m[0]>=criterion['min_macro_skill'] and m[1]>=criterion['min_positive_folds'] and m[2]>=0
                and (k[0]!='ridge_residual' or k[1]==best_tds)
                and (k[1]!='history' or k[0] in (*BASELINES,'ridge_residual','ridge_own')
                     or m[0]>=results.get((k[0],'none'),(-np.inf,0,0))[0]))}
            selected,variant = max(available,key=lambda k:available[k][0])
            spec = fit(selected,p,h,dev['train'][2],paired[-1][0],variant)
            calib = forecast_pairs(dev['calibration'][0],dev['calibration'][2],p,h,previous)
            spec['band'], comparisons = calibrate(spec,dev['calibration'][2],calib,previous['interval_coverage'])
            calibration_records.append({'parameter':p,'horizon':h,'selected':spec['band'],'comparison':comparisons})
            spec.update(change_cutoff=float((paired[-1][0].actual-paired[-1][0].persistence).abs().quantile(.75)),
                        validation_skill_pct=100*available[selected,variant][0],
                        tds_variant='not_used' if selected in BASELINES or selected=='ridge_own' and p!='tds' else variant,
                        readiness='baseline_only' if selected in BASELINES else 'experimental')
            model_specs[f'{p}:{h}']=spec
    pd.DataFrame(rows).to_csv(out/'forecast_walk_forward.csv',index=False)
    pd.DataFrame(ablations).to_csv(out/'tds_ablation_walk_forward.csv',index=False)
    write_json(out/'interval_calibration.json',calibration_records)
    risks, feasibility = risk_v21.develop_risk({k:v[0] for k,v in dev.items()}, {k:v[2] for k,v in dev.items()},previous,config,model_specs)
    write_json(out/'risk_feasibility.json',feasibility)
    old_bundle = joblib.load(previous_dir/'bundle.joblib')
    comparisons = {}
    for name in ('selection','calibration'):
        cleaned,base,enhanced = dev[name]
        data,_ = events_v21.detect(cleaned,base,enhanced,anomalies,previous,config)
        comparisons[name] = {'previous':anomaly_report(cleaned,base,old_bundle['anomaly'],previous),
                             'optimized':events_v21.evidence(cleaned,data,config['anomaly_events'],raw.pool_id.iloc[0])}
    write_json(out/'anomaly_development.json',comparisons)
    bundle = {**old_bundle,'version':optimization.VERSION,'forecasts':model_specs,'anomaly':anomalies,'risk':risks,'optimized_policy':config}
    joblib.dump(bundle,out/'bundle.joblib',compress=3)
    write_json(out/'freeze.json',{'version':optimization.VERSION,'sha256_bundle':digest(out/'bundle.joblib'),
                                  'sha256_source':digest(data_path),'code_sha256': code(), 'versions':versions(),
                                  'previous_bundle_sha256':old['sha256_bundle'],'previous_split':old['split'],
                                  'walk_forward_train_boundaries':[train.created_at.iloc[i].isoformat() for i in (c1,c2)],
                                  'selection':{k:{n:v for n,v in s.items() if n not in ('model','features')} for k,s in model_specs.items()},
                                  'old_holdout':'PREVIOUSLY_OBSERVED_BENCHMARK_ONLY'})


def code():
    root = Path(optimization.__file__).parent
    return {p.name:digest(p) for p in [Path(__file__),*(root/n for n in ('data.py','anomaly.py','risk.py','policy.json','policy_v21.json','optimization.py','events_v21.py','risk_v21.py'))]}


def evaluate(data_path,out,previous_dir,prospective=False):
    frozen = json.loads((out/'freeze.json').read_text(encoding='utf-8'))
    if frozen['sha256_bundle']!=digest(out/'bundle.joblib') or frozen['code_sha256']!=code():
        raise ValueError('Freeze verification failed')
    previous = joblib.load(previous_dir/'bundle.joblib')
    if frozen['previous_bundle_sha256']!=digest(previous_dir/'bundle.joblib'):
        raise ValueError('Comparison baseline mismatch')
    bundle = joblib.load(out/'bundle.joblib')
    p0,config = bundle['policy'],bundle['optimized_policy']
    data = source_data(data_path)
    if prospective:
        if len(data)==0 or data.created_at.iloc[0]<=pd.Timestamp(frozen['previous_split']['test']['last_utc']):
            raise ValueError('Prospective data must start after the entire previous benchmark')
        if set(data.pool_id)!={bundle['pond_id']}:
            raise ValueError('Use a separate transfer protocol for a different pond')
        destination = out/('prospective-'+digest(data_path)[:12])
        destination.mkdir()
        label = 'PROSPECTIVE_SAME_POND_AFTER_FREEZE_DATA'
    else:
        if frozen['sha256_source']!=digest(data_path) or (out/'forecast_benchmark.csv').exists():
            raise ValueError('Observed benchmark requires original source and a fresh frozen result')
        data = split_data(data)['test']
        destination = out
        label = 'PREVIOUSLY_OBSERVED_BENCHMARK'
    clean,base,x = inputs(data,p0)
    reports,predictions = [],[]
    for key,spec in bundle['forecasts'].items():
        p,h = spec['parameter'],spec['horizon']
        pairs = forecast_pairs(clean,x,p,h,p0)
        new = optimization.values(spec,x.loc[pairs.index])
        prior = previous['forecasts'][key]
        old = pairs.persistence.to_numpy() if prior['model'] is None else prior['model'].predict(base.loc[pairs.index,prior['features']])
        radius = optimization.interval_width(spec,x.loc[pairs.index])
        changed = (pairs.actual-pairs.persistence).abs().gt(spec['change_cutoff']).to_numpy()
        for portion,mask in [('all',np.ones(len(new),dtype=bool)),('stable',~changed),('changing',changed)]:
            sub = pairs.iloc[mask]
            m_new,m_old = metrics(sub,new[mask]),metrics(sub,old[mask])
            errors = (sub.actual-new[mask]).to_numpy()
            band = radius[mask]
            reports.append(dict(period=label,parameter=p,horizon=h,portion=portion,n=len(sub),
                                previous_algorithm=prior['algorithm'],optimized_algorithm=spec['algorithm'],readiness=spec['readiness'],
                                **{f'previous_{k}':v for k,v in m_old.items() if k!='n'},
                                **{f'optimized_{k}':v for k,v in m_new.items() if k!='n'},
                                interval_nominal=p0['interval_coverage'],interval_coverage=float(np.mean(np.abs(errors)<=band)) if len(errors) and np.isfinite(band).all() else None,
                                mean_interval_width=float(2*band.mean()) if len(band) and np.isfinite(band).all() else None,
                                previous_interval_coverage=float(np.mean(np.abs(sub.actual-old[mask])<=prior['interval_radius'])) if len(sub) and prior['interval_radius'] is not None else None,
                                residual_lag1=float(pd.Series(errors).autocorr()) if len(errors)>3 and np.std(errors)>0 else None))
        predictions.append(pairs.assign(parameter=p,horizon=h,prediction=new,previous=old,interval_radius=radius).rename_axis('origin_at'))
    pd.DataFrame(reports).to_csv(destination/'forecast_benchmark.csv',index=False)
    pd.concat(predictions).to_csv(destination/'forecast_test_predictions.csv')
    signals,_ = events_v21.detect(clean,base,x,bundle['anomaly'],p0,config)
    write_json(destination/'anomaly_benchmark.json',{'period':label,'previous':anomaly_report(clean,base,previous['anomaly'],p0),
               'optimized':events_v21.evidence(clean,signals,config['anomaly_events'],bundle['pond_id'])})
    write_json(destination/'risk_benchmark.json',{'period':label,'targets':risk_v21.benchmark_risk(clean,x,p0,config,bundle['forecasts'],bundle['risk'])})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['develop','benchmark','prospective'])
    parser.add_argument('--csv',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--previous',type=Path,default=Path('artifacts'))
    args = parser.parse_args()
    with threadpool_limits(limits=2):
        if args.stage=='develop':
            args.output.mkdir(parents=True)
            develop(args.csv,args.output,args.previous)
        else:
            evaluate(args.csv,args.output,args.previous,args.stage=='prospective')
    print(f'{args.stage} complete: {args.output}',flush=True)


if __name__=='__main__':
    main()
