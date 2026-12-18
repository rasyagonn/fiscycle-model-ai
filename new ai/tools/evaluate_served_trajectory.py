"""Score the final serving gate on the previously observed chronological benchmark."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from train_trajectory import ROOT, build, crossing_rows, metrics, predictions
from app.water_v2.data import HORIZONS
from app.water_v2.optimization import enrich, values as legacy_values
from app.water_v3.model import load, sha
from app.water_v3.release import load_policy
from app.water_v3.trajectory import GRID, SERVING_GUARD, load_trajectory, valid_predictions


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv',type=Path,default=ROOT/'data/data_control.csv')
    parser.add_argument('--reports',type=Path,default=ROOT/'reports/intelligence/forecast')
    args=parser.parse_args()
    artifact,freeze=load_trajectory()
    if sha(args.csv)!=freeze['training_data_sha256']:
        raise ValueError('Dataset differs from the frozen training manifest')
    base,_=load(ROOT/'artifacts/v3.0.0-shadow')
    raw=pd.read_csv(args.csv)
    raw['created_at']=pd.to_datetime(raw.created_at,utc=True,format='mixed')
    test=raw[raw.created_at>=pd.Timestamp(freeze['test_first_utc'])].sort_values('created_at')
    clean,x,labels=build(test,base['policy'])
    legacy=enrich(clean,x,base['policy'])
    limits=load_policy()['pond_thresholds'][artifact['pond_id']]
    rows=[]
    crossing=[]
    stability={}
    for p,spec in artifact['parameters'].items():
        current=x[p].to_numpy()
        candidates=predictions(x,p,spec['estimators'],base['policy'])
        final=np.empty_like(labels[p])
        for idx,h in enumerate(GRID):
            if h in HORIZONS:
                old=base['forecasts'][f'{p}:{h}']
                method='v3_anchor_'+old['algorithm']
                value=valid_predictions(legacy_values(old,legacy),current,p,base['policy'])[0]
            else:
                method='persistence' if p in SERVING_GUARD else spec['selected'][h]
                value=candidates[method][:,idx]
            final[:,idx]=value
            rows.append({'parameter':p,'horizon':h,'method':method,
                         'serving_guard':SERVING_GUARD.get(p) if h not in HORIZONS else None,
                         **metrics(labels[p][:,idx],value,current)})
        crossing.extend(crossing_rows(labels[p],final,current,p,limits[p]))
        complete=np.isfinite(labels[p]).all(axis=1)
        def variation(values):
            return np.abs(np.diff(np.column_stack((current[complete],values[complete])),axis=1)).sum(axis=1)
        stability[p]={'n':int(complete.sum()),'forecast_median_total_variation':float(np.median(variation(final))),
                      'observed_median_total_variation':float(np.median(variation(labels[p])))}
    frame=pd.DataFrame(rows)
    frame.to_csv(args.reports/'served_test_per_horizon.csv',index=False)
    pd.DataFrame(crossing).to_csv(args.reports/'served_test_path_crossing.csv',index=False)
    result={'scope':'POST_TEST_SERVING_GUARD_DIAGNOSTIC_ON_EXISTING_BENCHMARK',
            'serving_guard':SERVING_GUARD,'parameter_macro_skill_pct':frame.groupby('parameter').skill_pct.mean().to_dict(),
            'stability':stability,'targets':len(frame),'trajectory_sha256':freeze['sha256_bundle']}
    (args.reports/'served_summary.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    with threadpool_limits(limits=2):
        main()
