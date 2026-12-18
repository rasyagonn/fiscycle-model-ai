"""Train and freeze lead-time candidates before evaluating the chronological test block."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.water_v2.data import HORIZONS, PARAMETERS, engineer, forecast_pairs, outside, prepare
from app.water_v2.optimization import enrich, values as legacy_values
from app.water_v3.model import load, sha
from app.water_v3.release import load_policy
from app.water_v3.trajectory import GRID, VERSION, feature_names, hgb_inputs, valid_predictions

BASELINES = ('persistence', 'historical_median')
CANDIDATES = (*BASELINES, 'lead_time_hgb', 'multioutput_ridge')


def build(block, policy):
    clean = prepare(block, policy)
    x = engineer(clean, policy)
    labels = {}
    for p in PARAMETERS:
        labels[p] = np.column_stack([
            forecast_pairs(clean, x, p, h, policy).actual.reindex(clean.index).to_numpy()
            for h in GRID
        ])
    return clean, x, labels


def train(x, actual, p, methods):
    columns = feature_names(p)
    X = x[columns].to_numpy(dtype=float)
    y = actual - x[p].to_numpy()[:, None]
    out = {}
    if 'lead_time_hgb' in methods:
        row, column = np.nonzero(np.isfinite(y) & (np.arange(len(y))[:, None] % 4 == 0))
        estimator = HistGradientBoostingRegressor(loss='absolute_error', max_iter=38, max_leaf_nodes=15,
                                                  min_samples_leaf=50, l2_regularization=1.0,
                                                  early_stopping=False, random_state=42)
        out['lead_time_hgb'] = estimator.fit(hgb_inputs(X[row], np.asarray(GRID)[column]), y[row, column])
    if 'multioutput_ridge' in methods:
        complete = np.isfinite(y).all(axis=1)
        estimator = make_pipeline(SimpleImputer(strategy='median'), StandardScaler(), Ridge(alpha=50.0))
        out['multioutput_ridge'] = estimator.fit(X[complete], y[complete])
    return out


def predictions(x, p, estimators, policy):
    current = x[p].to_numpy()[:, None]
    X = x[feature_names(p)].to_numpy(dtype=float)
    now = np.repeat(current, len(GRID), axis=1)
    median = np.repeat(x[f'{p}_median30'].to_numpy()[:, None], len(GRID), axis=1)
    out = {'persistence': now, 'historical_median': median}
    if 'lead_time_hgb' in estimators:
        conditioned = hgb_inputs(np.repeat(X, len(GRID), axis=0), np.tile(GRID, len(X)))
        out['lead_time_hgb'] = current + estimators['lead_time_hgb'].predict(conditioned).reshape(now.shape)
    if 'multioutput_ridge' in estimators:
        out['multioutput_ridge'] = current + estimators['multioutput_ridge'].predict(X)
    return {k:valid_predictions(v.ravel(), now.ravel(), p, policy)[0].reshape(now.shape) for k,v in out.items()}


def metrics(actual, predicted, last):
    eligible = np.isfinite(actual)
    e = predicted[eligible] - actual[eligible]
    baseline = np.abs(last[eligible] - actual[eligible]).mean()
    mae = np.abs(e).mean()
    return {'n':int(len(e)), 'mae':float(mae), 'rmse':float(np.sqrt(np.mean(np.square(e)))),
            'bias':float(e.mean()), 'persistence_mae':float(baseline),
            'skill_pct':float(100*(1-mae/baseline)) if baseline else None}


def write_json(file, data):
    file.write_text(json.dumps(data, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def select(history):
    selected = {}
    for p in PARAMETERS:
        selected[p] = {}
        for h in GRID:
            series = history[(history.parameter == p) & (history.horizon == h)]
            summary = series.groupby('method').skill_pct.agg(['mean',lambda scores:(scores>0).sum()])
            eligible = summary[(summary['mean']>=2) & (summary.iloc[:,1]>=2)]
            selected[p][h] = str(eligible['mean'].idxmax()) if not eligible.empty else 'persistence'
    return selected


def crossing_rows(actual, predicted, current, p, rule):
    result=[]
    for h in HORIZONS:
        n=h//3
        valid=np.isfinite(actual[:,:n]).all(axis=1) & np.isfinite(current)
        valid &= ~outside(pd.Series(current), rule).to_numpy()
        true = outside(pd.Series(actual[valid,:n].ravel()),rule).to_numpy().reshape(-1,n).any(axis=1)
        forecast = outside(pd.Series(predicted[valid,:n].ravel()),rule).to_numpy().reshape(-1,n).any(axis=1)
        result.append({'parameter':p,'horizon':h,'n':int(valid.sum()),'tp':int((true & forecast).sum()),
                       'fp':int((~true & forecast).sum()),'fn':int((true & ~forecast).sum()),
                       'tn':int((~true & ~forecast).sum())})
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', type=Path, default=ROOT/'data/data_control.csv')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reports', type=Path, required=True)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    args.reports.mkdir(parents=True,exist_ok=True)
    anchor, anchor_manifest=load(ROOT/'artifacts/v3.0.0-shadow')
    policy=anchor['policy']
    df=pd.read_csv(args.csv)
    df['created_at']=pd.to_datetime(df.created_at,utc=True,format='mixed')
    df=df.sort_values('created_at').reset_index(drop=True)
    assert df.pool_id.nunique()==1 and df.pool_id.iloc[0]==anchor['pond_id']
    assert not df.created_at.duplicated().any()
    test_start=pd.Timestamp(json.loads((ROOT/'artifacts/freeze.json').read_text())['split']['test']['first_utc'])
    development=df[df.created_at<test_start].reset_index(drop=True)
    cuts=[int(len(development)*f) for f in (.4,.6,.8,1.)]
    history=[]
    folds=[]
    for fold,(left,right) in enumerate(zip(cuts,cuts[1:]),1):
        training=development.iloc[:left]
        validation=development.iloc[left:right]
        folds.append({'fold':fold,'train_rows':len(training),'valid_rows':len(validation),
                      'train_end':training.created_at.iloc[-1].isoformat(),
                      'validation_start':validation.created_at.iloc[0].isoformat(),
                      'validation_end':validation.created_at.iloc[-1].isoformat()})
        _, X, y=build(training,policy)
        _, V, z=build(validation,policy)
        for p in PARAMETERS:
            estimators=train(X,y[p],p,CANDIDATES)
            predicted=predictions(V,p,estimators,policy)
            for method, curve in predicted.items():
                for i,h in enumerate(GRID):
                    history.append({'fold':fold,'parameter':p,'horizon':h,'method':method,
                                    **metrics(z[p][:,i],curve[:,i],V[p].to_numpy())})
        print(f'Completed development fold {fold}',flush=True)
    scores=pd.DataFrame(history)
    scores.to_csv(args.reports/'rolling_validation.csv',index=False)
    decisions=select(scores)
    _, X, y=build(development,policy)
    bundle={'version':VERSION,'pond_id':anchor['pond_id'],
            'latest_fit_at':development.created_at.iloc[-1].isoformat(),'parameters':{}}
    for p in PARAMETERS:
        used=set(decisions[p].values())
        bundle['parameters'][p]={'selected':decisions[p], 'features':feature_names(p),
                                  'estimators':train(X,y[p],p,used)}
    artifact=args.output/'bundle.joblib'
    joblib.dump(bundle,artifact,compress=3)
    write_json(args.output/'freeze.json',{'version':VERSION,'sha256_bundle':sha(artifact),
               'training_data_sha256':sha(args.csv),'anchor_bundle_sha256':anchor_manifest['sha256_bundle'],
               'training_script_sha256':sha(Path(__file__)),'test_first_utc':test_start.isoformat(),
               'train_last_utc':bundle['latest_fit_at'],'folds':folds,
               'selection':'Mean improvement >= 2% versus persistence, positive gain in at least 2 of 3 folds; existing anchors retained',
               'hgb_training_origin_stride':4,'selected':decisions})
    print('Frozen before test predictions',flush=True)

    test=df[df.created_at>=test_start]
    clean,X,y=build(test,policy)
    legacy=enrich(clean,X,policy)
    limits=load_policy()['pond_thresholds'][bundle['pond_id']]
    results=[]
    crossings=[]
    stability={}
    for p,spec in bundle['parameters'].items():
        candidates=predictions(X,p,spec['estimators'],policy)
        predicted=np.empty_like(y[p])
        for i,h in enumerate(GRID):
            method=spec['selected'][h]
            curve=candidates[method][:,i]
            if h in HORIZONS:
                base=anchor['forecasts'][f'{p}:{h}']
                method='v3_anchor_'+base['algorithm']
                curve=valid_predictions(legacy_values(base,legacy),X[p].to_numpy(),p,policy)[0]
            predicted[:,i]=curve
            results.append({'parameter':p,'horizon':h,'method':method,
                            **metrics(y[p][:,i],curve,X[p].to_numpy())})
        crossings.extend(crossing_rows(y[p],predicted,X[p].to_numpy(),p,limits[p]))
        complete=np.isfinite(y[p]).all(axis=1)
        variation=np.abs(np.diff(np.column_stack((X.loc[complete,p],predicted[complete])),axis=1)).sum(axis=1)
        actual_variation=np.abs(np.diff(np.column_stack((X.loc[complete,p],y[p][complete])),axis=1)).sum(axis=1)
        stability[p]={'complete_origins':int(complete.sum()),'median_forecast_total_variation':float(np.median(variation)),
                      'median_observed_total_variation':float(np.median(actual_variation))}
    pd.DataFrame(results).to_csv(args.reports/'test_per_horizon.csv',index=False)
    pd.DataFrame(crossings).to_csv(args.reports/'test_path_crossing.csv',index=False)
    write_json(args.reports/'evaluation.json',{'data_rows':len(df),'development_rows':len(development),'test_rows':len(test),
               'test_end_utc':test.created_at.iloc[-1].isoformat(),'artifact_sha256_after_test':sha(artifact),
               'scope':'PREVIOUSLY_OBSERVED_BENCHMARK_CHRONOLOGICALLY_EXCLUDED_FROM_NEW_TRAINING',
               'stability':stability})
    print(f'Evaluated {len(results)} parameter-horizon pairs across {len(test)} test observations',flush=True)


if __name__=='__main__':
    with threadpool_limits(limits=3):
        main()
