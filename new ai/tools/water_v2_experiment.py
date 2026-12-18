"""Run development first, then evaluate the frozen Water V2 bundle explicitly."""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, root_mean_squared_error, r2_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits
from xgboost import XGBRegressor
from lightgbm import LGBMRegressor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.water_v2.anomaly import fit_anomaly, score_anomaly
from app.water_v2.data import (PARAMETERS, HORIZONS, POLICY_PATH, engineer, feature_columns,
                               forecast_pairs, prepare, read_policy)
from app.water_v2.risk import feasibility

SEED = 42
ALGORITHMS = ('persistence', 'linear', 'random_forest', 'xgboost', 'lightgbm')
VERSION = 'water-v2.0.0-experimental'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def code_hashes():
    source = POLICY_PATH.parent
    files = [Path(__file__), *(source/name for name in ('data.py', 'anomaly.py', 'risk.py'))]
    return {p.name: digest(p) for p in files}


def versions():
    return {'python': platform.python_version(), **{p: version(p) for p in (
        'numpy', 'pandas', 'scikit-learn', 'scipy', 'lightgbm', 'xgboost', 'joblib', 'threadpoolctl', 'pydantic', 'matplotlib')}}


def source_data(path):
    df = pd.read_csv(path, low_memory=False)
    ts = pd.to_datetime(df.created_at, utc=True, format='mixed')
    return df.assign(created_at=ts).sort_values('created_at', kind='stable').reset_index(drop=True)


def audit(raw, train, clean, out):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt
    t = raw.created_at
    time_wib = t.dt.tz_convert('Asia/Jakarta').dt.tz_localize(None)
    gaps = t.diff().dt.total_seconds().dropna()
    observed_wib = pd.to_datetime(raw.created_at_wib, format='mixed', errors='coerce')
    audit_result = {
        'dimensions': list(raw.shape), 'columns': list(raw), 'dtypes': raw.dtypes.astype(str).to_dict(),
        'pond_counts': raw.pool_id.value_counts().to_dict(), 'id_duplicates': int(raw.id.duplicated().sum()),
        'duplicate_rows': int(raw.duplicated().sum()), 'duplicate_timestamps': int(t.duplicated().sum()),
        'timestamp_wib_disagreements': int((time_wib != observed_wib).sum()),
        'missing': raw.isna().sum().to_dict(), 'utc_start': t.iloc[0].isoformat(), 'utc_end': t.iloc[-1].isoformat(),
        'wib_start': time_wib.iloc[0].isoformat(), 'wib_end': time_wib.iloc[-1].isoformat(),
        'cadence_seconds': gaps.describe(percentiles=[.01,.25,.5,.75,.95,.99]).to_dict(),
        'gaps_gt_seconds': {s: int(gaps.gt(s).sum()) for s in (180, 300, 600, 3600, 86400)},
        'distribution_scope': 'TRAIN_ONLY',
        'train_parameters': clean[list(PARAMETERS)].describe(percentiles=[.01,.25,.5,.75,.99]).to_dict(),
        'train_pearson': clean[list(PARAMETERS)].corr().round(6).to_dict(),
        'train_spearman': clean[list(PARAMETERS)].corr(method='spearman').round(6).to_dict(),
        'train_qa': {p: clean[f'{p}_qa'].value_counts().to_dict() for p in PARAMETERS},
        'train_parameter_zeros': {p: int(clean[p].eq(0).sum()) for p in PARAMETERS},
    }
    write_json(out/'data_audit.json', audit_result)
    wib = train.created_at.dt.tz_convert('Asia/Jakarta')
    daily = train.assign(day=wib.dt.date).groupby('day')[[*PARAMETERS, 'ph_noise_mv']].median()
    daily.to_csv(out/'daily_train_medians_wib.csv')
    clean[list(PARAMETERS)].groupby(clean.index.tz_convert('Asia/Jakarta').hour).median().to_csv(out/'hourly_train_medians_wib.csv')
    fig, axs = plt.subplots(3, 2, figsize=(12, 9), layout='constrained')
    for ax, p in zip(axs.flat, (*PARAMETERS, 'ph_noise_mv'), strict=False):
        ax.plot(daily.index, daily[p], marker='.', ms=3)
        ax.set_title(f'{p} · median harian train (WIB)'); ax.tick_params(axis='x', rotation=22)
    axs.flat[-1].hist(gaps.clip(upper=600), bins=40)
    axs.flat[-1].set_title('Jeda sampling (detik), dipotong di 600')
    fig.savefig(out/'eda.png', dpi=135)
    plt.close(fig)


def estimator(name):
    if name == 'linear':
        return make_pipeline(SimpleImputer(strategy='median', keep_empty_features=True), StandardScaler(), LinearRegression())
    if name == 'random_forest':
        return RandomForestRegressor(n_estimators=32, max_depth=7, min_samples_leaf=20, max_features=.6,
                                     max_samples=.65, random_state=SEED, n_jobs=2)
    if name == 'xgboost':
        return XGBRegressor(n_estimators=110, max_depth=4, learning_rate=.07, subsample=.85, colsample_bytree=.8,
                            random_state=SEED, n_jobs=2, tree_method='hist')
    if name == 'lightgbm':
        return LGBMRegressor(n_estimators=110, num_leaves=15, learning_rate=.07, min_child_samples=45,
                            random_state=SEED, n_jobs=2, verbosity=-1)
    raise ValueError(name)


def fit(name, features, pairs, cols):
    model = estimator(name)
    model.fit(features.loc[pairs.index, cols], pairs.actual)
    return model


def predict(model, features, pairs, cols):
    return pairs.persistence.to_numpy() if model is None else model.predict(features.loc[pairs.index, cols])


def metrics(df, yhat):
    if len(df) == 0:
        return dict(n=0, mae=None, rmse=None, r2=None, bias=None, persistence_mae=None, skill_pct=None)
    mae = mean_absolute_error(df.actual, yhat)
    base = mean_absolute_error(df.actual, df.persistence)
    return dict(n=len(df), mae=mae, rmse=root_mean_squared_error(df.actual, yhat),
                r2=r2_score(df.actual, yhat) if len(df)>1 and df.actual.nunique()>1 else None,
                bias=float(np.mean(yhat-df.actual)), persistence_mae=base, skill_pct=100*(1-mae/base) if base else None)


def interval_radius(observations, predicted, coverage):
    residuals = np.sort(np.abs(observations-predicted))
    rank = int(np.ceil((len(residuals)+1)*coverage))
    return float(residuals[rank-1]) if 0 < rank <= len(residuals) and len(residuals) >= 100 else None


def anomaly_report(clean, features, bundle, policy):
    flags, scores = score_anomaly(clean, features, bundle, policy)
    days = clean.index.tz_convert('Asia/Jakarta').normalize().nunique()
    rule = np.logical_or.reduce([flag.to_numpy() for group in flags.values() for flag in group.values()])
    model_flags = np.zeros(len(clean), dtype=bool)
    views = {}
    for key, result in scores.items():
        values = result['scores']
        model_flags |= result['flagged']
        valid_scores = values[np.isfinite(values)]
        views[key] = {'eligible': len(valid_scores), 'alerts': int(result['flagged'].sum()),
                      'score_quantiles': dict(zip(('q50','q95','q99'), np.quantile(valid_scores, [.5,.95,.99]).tolist())) if len(valid_scores) else {},
                      'cutoff': bundle['views'][key]['cutoff']}
    cases = []
    for name, mask in [('RULE_AND_ML', rule & model_flags), ('ML_ONLY', model_flags & ~rule), ('RULE_ONLY', rule & ~model_flags)]:
        for idx in np.flatnonzero(mask)[:3]:
            cases.append({'utc': clean.index[idx].isoformat(), 'type': name,
                          'rules': [f'{p}:{r}' for p, fs in flags.items() for r, f in fs.items() if f.iloc[idx]],
                          'views': [k for k, v in scores.items() if v['flagged'][idx]]})
    return {'rows': len(clean), 'calendar_days_wib': days, 'rule_alert_rows': int(rule.sum()),
            'ml_alert_rows': int(model_flags.sum()), 'both_alert_rows': int((rule & model_flags).sum()),
            'hybrid_alert_rows_per_observed_calendar_day': float((rule | model_flags).sum()/days), 'views': views,
            'rule_counts': {p:{k:int(v.sum()) for k,v in rows.items()} for p, rows in flags.items()},
            'ground_truth': 'NOT_AVAILABLE', 'case_review_candidates': cases}


def split_data(raw):
    train_end, val_end = int(.70*len(raw)), int(.85*len(raw))
    calibration = (val_end+train_end)//2
    return {'train': raw.iloc[:train_end], 'selection': raw.iloc[train_end:calibration],
            'calibration': raw.iloc[calibration:val_end], 'test': raw.iloc[val_end:]}


def development(source, out, policy):
    if (out/'freeze.json').exists():
        raise SystemExit('Use a new output directory for a new development run')
    split = split_data(source)
    dev = {k: prepare(split[k], policy) for k in ('train','selection','calibration')}
    audit(source, split['train'], dev['train'], out)
    features = {k: engineer(v, policy) for k,v in dev.items()}
    a = fit_anomaly(features['train'], features['selection'], policy)
    write_json(out/'anomaly_validation.json', anomaly_report(dev['calibration'], features['calibration'], a, policy))
    rows, ablation, models = [], [], {}
    for p in PARAMETERS:
        for h in HORIZONS:
            print(f'Train {p} +{h}m', flush=True)
            pairs = {k: forecast_pairs(dev[k], features[k], p, h, policy) for k in dev}
            train, valid, calibration = (pairs[k] for k in ('train','selection','calibration'))
            x_train, x_valid, x_cal = (features[k] for k in ('train','selection','calibration'))
            cols = feature_columns(x_train)
            scores = {}
            for name in ALGORITHMS:
                model = None if name == 'persistence' else fit(name, x_train, train, cols)
                evaluation = metrics(valid, predict(model, x_valid, valid, cols))
                scores[name] = (evaluation, model)
                rows.append(dict(parameter=p, horizon=h, algorithm=name, n_train=len(train), **evaluation))
            learned = min(ALGORITHMS[1:], key=lambda n: scores[n][0]['mae'])
            gain = scores[learned][0]['skill_pct']
            chosen = learned if gain is not None and gain >= 100*policy['minimum_validation_skill'] else 'persistence'
            fitted = scores[chosen][1]
            band = interval_radius(calibration.actual.to_numpy(), predict(fitted, x_cal, calibration, cols), policy['interval_coverage'])
            models[f'{p}:{h}'] = dict(parameter=p, horizon=h, algorithm=chosen, model=fitted, features=cols,
                                     interval_radius=band, n_calibration=len(calibration), selection=scores[chosen][0],
                                     change_cutoff=float((train.actual-train.persistence).abs().quantile(.75)))
            base_mae = scores[learned][0]['mae']
            for variant in ('no_tds','diagnostics','later_only'):
                if variant == 'no_tds' and p == 'tds':
                    continue
                vcols = feature_columns(x_train, variant)
                if variant == 'later_only':
                    after_change = dev['train'].loc[pd.Timestamp(policy['regime_split_utc']):]
                    later_features = engineer(after_change, policy)
                    block = forecast_pairs(after_change, later_features, p, h, policy)
                    refit = fit(learned, later_features, block, vcols)
                else:
                    block = train
                    refit = fit(learned, x_train, block, vcols)
                m = metrics(valid, predict(refit, x_valid, valid, vcols))
                ablation.append(dict(parameter=p, horizon=h, algorithm=learned, variant=variant,
                                     n_train=len(block), base_mae=base_mae,
                                     relative_mae_change_pct=100*(m['mae']/base_mae-1) if base_mae else None, **m))
    pd.DataFrame(rows).to_csv(out/'forecast_validation.csv', index=False)
    pd.DataFrame(ablation).to_csv(out/'forecast_ablations.csv', index=False)
    write_json(out/'risk_feasibility_development.json', {k:feasibility(v, policy) for k,v in dev.items()})
    bundle = dict(version=VERSION, pond_id=source.pool_id.iloc[0], policy=policy, anomaly=a, forecasts=models,
                  latest_fit_at=dev['calibration'].index[-1].isoformat(), versions=versions())
    joblib.dump(bundle, out/'bundle.joblib', compress=3)
    return {'version':VERSION, 'split': {k: {'rows':len(v), 'first_utc':v.created_at.iloc[0].isoformat(),
                                             'last_utc':v.created_at.iloc[-1].isoformat()} for k,v in split.items()},
            'seed':SEED, 'versions':versions(), 'sha256_bundle':digest(out/'bundle.joblib'), 'code_sha256':code_hashes(),
            'test_status_at_freeze':'UNOPENED_FOR_MODEL_EVALUATION',
            'selection': {k:{n:v for n,v in row.items() if n not in ('model','features')} for k,row in models.items()}}


def holdout(source, out, bundle):
    policy = bundle['policy']
    clean = prepare(split_data(source)['test'], policy)
    features = engineer(clean, policy)
    rows, predictions = [], []
    for spec in bundle['forecasts'].values():
        p,h = spec['parameter'],spec['horizon']
        df = forecast_pairs(clean, features, p, h, policy)
        yhat = predict(spec['model'], features, df, spec['features'])
        radius = spec['interval_radius']
        change = (df.actual-df.persistence).abs().to_numpy() > spec['change_cutoff']
        for name, mask in [('all', np.ones(len(df), dtype=bool)), ('stable', ~change), ('changing', change)]:
            subset = df.iloc[mask]
            test_metrics = metrics(subset, yhat[mask])
            rows.append(dict(parameter=p, horizon=h, algorithm=spec['algorithm'], portion=name, **test_metrics,
                             interval_coverage=float(np.mean(np.abs(subset.actual-yhat[mask]) <= radius)) if len(subset) and radius is not None else None,
                             interval_radius=radius, origin_coverage=len(df)/len(clean),
                             readiness='baseline_only' if spec['model'] is None else 'experimental'))
        predictions.append(df.assign(parameter=p, horizon=h, prediction=yhat).rename_axis('origin_at'))
    pd.DataFrame(rows).to_csv(out/'forecast_test.csv', index=False)
    pd.concat(predictions).to_csv(out/'forecast_test_predictions.csv')
    write_json(out/'anomaly_test.json', anomaly_report(clean, features, bundle['anomaly'], policy))
    write_json(out/'risk_feasibility_test.json', feasibility(clean, policy))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['develop','test'])
    parser.add_argument('--csv', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--policy', type=Path, default=POLICY_PATH)
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    frozen = out/'freeze.json'
    source_hash = digest(args.csv)
    with threadpool_limits(limits=2):
        if args.phase == 'develop':
            record = development(source_data(args.csv), out, read_policy(args.policy))
            write_json(frozen, {**record, 'sha256_source':source_hash, 'sha256_policy':digest(args.policy)})
        else:
            record = json.loads(frozen.read_text(encoding='utf-8'))
            for name, actual in [('sha256_source',source_hash),('sha256_policy',digest(args.policy)),
                                 ('sha256_bundle',digest(out/'bundle.joblib')),('code_sha256',code_hashes()),('versions',versions())]:
                if record[name] != actual:
                    raise SystemExit(f'Frozen evaluation mismatch: {name}')
            if (out/'forecast_test.csv').exists():
                raise SystemExit('Test has already been evaluated in this run')
            holdout(source_data(args.csv), out, joblib.load(out/'bundle.joblib'))
    print(f'{args.phase} complete: {out}', flush=True)


if __name__ == '__main__':
    main()
