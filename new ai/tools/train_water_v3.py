"""Versioned V3 candidates. Original test is an observed benchmark only."""
import argparse
import json
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.water_v2 import events_v21, optimization
from app.water_v2.data import PARAMETERS, HORIZONS, forecast_pairs
from app.water_v3 import risk
from app.water_v3.forecasting import ChangeMagnitude
from app.water_v3.model import VERSION, UNITS, sha
from optimize_water_v21 import calibrate, fit, inputs
from water_v2_experiment import metrics, source_data, split_data, versions, write_json


def candidate(name,p,h,x,pair,tds):
    if name!='change_magnitude':
        return fit(name,p,h,x,pair,tds)
    cols = optimization.columns_for(x,p,tds=tds)
    model = ChangeMagnitude().fit(x.loc[pair.index,cols],pair.actual-pair.persistence)
    return {'parameter':p,'horizon':h,'algorithm':name,'kind':name,'model':model,'features':cols,'residual':True,'shrink':1.}


def train(raw, old, out, fresh, prior_sha, new_boundary=None):
    previous = old['policy']
    if fresh:
        # New observations must reach fitting as well as separate selection/calibration blocks.
        n = len(raw)-new_boundary
        b1,b2,b3=(new_boundary+int(n*f) for f in (.55,.70,.85))
        split={'train':raw.iloc[:b1],'selection':raw.iloc[b1:b2],'calibration':raw.iloc[b2:b3],'test':raw.iloc[b3:]}
        for part in ('selection','calibration','test'):
            window=split[part].created_at
            if len(window)<100 or window.iloc[-1]-window.iloc[0]<pd.Timedelta(minutes=210):
                raise ValueError(f'New {part} block needs 100 rows and at least 210 minutes for warmup and evaluation')
    else:
        split = split_data(raw)
    fit_data = split['train']
    dev = {k:inputs(split[k],previous) for k in ('train','selection','calibration')}
    cut1,cut2 = int(len(fit_data)*.62),int(len(fit_data)*.80)
    folds = [(inputs(fit_data.iloc[:cut1],previous),inputs(fit_data.iloc[cut1:cut2],previous)),
             (inputs(fit_data.iloc[:cut2],previous),inputs(fit_data.iloc[cut2:],previous)),
             (dev['train'],dev['selection'])]
    forecast, validation = {}, []
    for p in PARAMETERS:
        for h in HORIZONS:
            key=f'{p}:{h}'
            prior=old['forecasts'][key]
            print(key,flush=True)
            use=prior.get('tds_variant','history')
            if p=='temperature' and not fresh:
                # Preserve the frozen strong model. Deployment uses the same feature schema.
                forecast[key]=prior
                validation.append({'parameter':p,'horizon':h,'algorithm':prior['algorithm'],'tds':use,'fold':'PRESERVED_V21'})
                continue
            selected_tds = use if p=='temperature' and use in {'none','history'} else 'history' if p=='tds' else 'none'
            alternatives=[('persistence',selected_tds),('drift',selected_tds),('median',selected_tds),('ridge_shrunk',selected_tds),
                          ('hist_residual',selected_tds),('change_magnitude',selected_tds)]
            if p!='tds':
                alternatives.append(('hist_residual','history' if selected_tds=='none' else 'none'))
            alternatives=list(dict.fromkeys(alternatives))
            scores={}
            for algorithm,variant in alternatives:
                gain=[]
                for number,((a,_,x),(b,_,z)) in enumerate(folds,1):
                    train_pair=forecast_pairs(a,x,p,h,previous)
                    val_pair=forecast_pairs(b,z,p,h,previous)
                    if min(len(train_pair),len(val_pair))<30:
                        raise ValueError(f'Insufficient eligible pairs for {p} +{h}m in chronological fold {number}')
                    spec=candidate(algorithm,p,h,x,train_pair,variant)
                    m=metrics(val_pair,optimization.values(spec,z.loc[val_pair.index]))
                    validation.append({'parameter':p,'horizon':h,'algorithm':algorithm,'tds':variant,'fold':number,**m})
                    gain.append(m['skill_pct'] if m['skill_pct'] is not None else -100.)
                # Conservative floor at persistence on each development fold, plus 5% average gain.
                if algorithm=='persistence' or min(gain)>=0 and np.mean(gain)>=5:
                    scores[algorithm,variant]=float(np.mean(gain))
            algorithm,variant=max(scores,key=scores.get)
            x=dev['train'][2]
            pairs=forecast_pairs(dev['train'][0],x,p,h,previous)
            spec=candidate(algorithm,p,h,x,pairs,variant)
            cal=forecast_pairs(dev['calibration'][0],dev['calibration'][2],p,h,previous)
            band,alternatives=calibrate(spec,dev['calibration'][2],cal,previous['interval_coverage'])
            spec.update(band=band,interval_comparison=alternatives,tds_variant=variant,validation_skill_pct=scores[algorithm,variant],
                        change_cutoff=float((pairs.actual-pairs.persistence).abs().quantile(.75)),
                        readiness='baseline_only' if spec['model'] is None else 'experimental')
            forecast[key]=spec
    cfg={**old['optimized_policy'],'research_thresholds':risk.registry(dev['train'][0],old['optimized_policy']),
         'risk_registry_version':'clarias-and-site-excursion-research-v3','operational_thresholds':{}}
    if fresh:
        encoded=json.dumps(cfg['research_thresholds'],sort_keys=True).encode()
        cfg['risk_registry_version']+='-'+__import__('hashlib').sha256(encoded).hexdigest()[:12]
    risk_models,feasibility=risk.develop({k:v[0] for k,v in dev.items()},{k:v[2] for k,v in dev.items()},previous,cfg,forecast)
    pd.DataFrame(validation).to_csv(out/'forecast_development.csv',index=False)
    write_json(out/'risk_feasibility.json',feasibility)
    write_json(out/'threshold_registry.json',{'units':UNITS,'measurement_validity':previous['validity'],
               'version':cfg['risk_registry_version'],'research_thresholds':cfg['research_thresholds'],'approved_operational_thresholds':{}})
    release = VERSION if not fresh else f"water-v3.challenger-{raw.created_at.iloc[-1].strftime('%Y%m%d%H%M%S')}"
    bundle={**old,'version':release,'forecasts':forecast,'risk':risk_models,'optimized_policy':cfg,
            'anomaly':events_v21.fit_events(dev['train'][1],dev['selection'][1],previous,cfg) if fresh else old['anomaly'],
            'policy':{**previous,'units':UNITS},'latest_fit_at':dev['calibration'][0].index[-1].isoformat()}
    joblib.dump(bundle,out/'bundle.joblib',compress=3)
    write_json(out/'freeze.json',{'version':release,'sha256_bundle':sha(out/'bundle.joblib'),'versions':versions(),
                                  'sensor_window_start':raw.created_at.iloc[0].isoformat(),'sensor_window_end':raw.created_at.iloc[-1].isoformat(),
                                  'training_cutoff':bundle['latest_fit_at'],'parent_sha256':prior_sha,
                                  'split':{k:{'rows':len(v),'last_observed':v.created_at.iloc[-1].isoformat()} for k,v in split.items()},
                                  'data_fingerprint':__import__('hashlib').sha256(pd.util.hash_pandas_object(raw,index=False).to_numpy().tobytes()).hexdigest(),
                                  'code_sha256':{p.name:sha(p) for p in Path('app/water_v3').glob('*.py') if p.name in {'model.py','risk.py','forecasting.py'}},
                                  'release_role':'challenger' if fresh else 'shadow_candidate','operational_authorization':False})
    return split['test'],bundle


def benchmark(block,bundle,old,out,scope):
    clean,base,x=inputs(block,bundle['policy'])
    sample=[]
    for key,spec in bundle['forecasts'].items():
        p,h=spec['parameter'],spec['horizon']
        pairs=forecast_pairs(clean,x,p,h,bundle['policy'])
        xb=x.loc[pairs.index]
        y=optimization.values(spec,xb) if len(xb) else np.array([])
        prior=optimization.values(old['forecasts'][key],xb) if len(xb) else np.array([])
        radii=optimization.interval_width(spec,xb)
        large=(pairs.actual-pairs.persistence).abs().gt(spec['change_cutoff']).to_numpy()
        for kind,mask in [('all',np.ones(len(y),dtype=bool)),('stable',~large),('changing',large)]:
            sub=pairs.iloc[mask]
            errors=np.abs(sub.actual-y[mask]); band=radii[mask]
            sample.append({'scope':scope,'parameter':p,'horizon':h,'portion':kind,'previous_algorithm':old['forecasts'][key]['algorithm'],
                           'algorithm':spec['algorithm'],'readiness':spec['readiness'],**metrics(sub,y[mask]),
                           'previous_mae':metrics(sub,prior[mask])['mae'],'previous_skill_pct':metrics(sub,prior[mask])['skill_pct'],
                           'median_ae':float(errors.median()) if len(errors) else None,
                           'interval_coverage':float(np.mean(errors<=band)) if len(errors) and np.isfinite(band).all() else None,
                           'interval_mean_width':float(np.mean(2*band)) if len(errors) and np.isfinite(band).all() else None})
    pd.DataFrame(sample).to_csv(out/'forecast_benchmark.csv',index=False)
    signals,_=events_v21.detect(clean,base,x,bundle['anomaly'],bundle['policy'],bundle['optimized_policy'])
    write_json(out/'anomaly_benchmark.json',{'scope':scope,**events_v21.evidence(clean,signals,bundle['optimized_policy']['anomaly_events'],bundle['pond_id'])})
    write_json(out/'risk_benchmark.json',{'scope':scope,'targets':risk.benchmark(clean,x,bundle)})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',type=Path,default=Path('data/data_control.csv'))
    parser.add_argument('--previous',type=Path,default=Path('artifacts/v2.1.0-optimized'))
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--new-csv',type=Path)
    parser.add_argument('--min-new',type=int,default=1000)
    args=parser.parse_args()
    path=args.previous/'bundle.joblib'
    assert sha(path)==json.loads((args.previous/'freeze.json').read_text())['sha256_bundle']
    old=joblib.load(path)
    raw=source_data(args.csv)
    if set(raw.pool_id)!={old['pond_id']}:
        raise ValueError('Training data must belong to the frozen pond')
    boundary=None
    if args.new_csv:
        recent=source_data(args.new_csv)
        if (len(recent)<args.min_new or set(recent.pool_id)!={old['pond_id']} or recent.created_at.duplicated().any()
                or recent.created_at.min()<=raw.created_at.max()):
            raise ValueError('Insufficient or overlapping new data; refusing retraining')
        boundary=len(raw)
        raw=pd.concat([raw,recent],ignore_index=True)
    args.output.mkdir(parents=True)
    with threadpool_limits(limits=2):
        block,bundle=train(raw,old,args.output,bool(args.new_csv),sha(path),boundary)
        scope='CHALLENGER_CHRONOLOGICAL_REVIEW_NOT_PROSPECTIVE' if args.new_csv else 'PREVIOUSLY_OBSERVED_BENCHMARK'
        benchmark(block,bundle,old,args.output,scope)
    print(args.output,flush=True)


if __name__=='__main__':
    main()
