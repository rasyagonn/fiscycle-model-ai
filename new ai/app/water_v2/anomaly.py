"""Rules plus two Isolation Forest views of the same four sensors."""
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline

from .data import PARAMETERS, outside


def eligibility(features, view):
    complete = features[list(PARAMETERS)].notna().all(axis=1)
    return complete & features.warm if view == 'context' else complete


def fit_anomaly(train, validation, policy):
    review = policy['engineering_review']
    contextual = list(PARAMETERS) + [f'{p}_{k}' for p in PARAMETERS for k in ('rate', 'mean30', 'std30', 'lag15', 'trend60')]
    results = {'jump_limits': {}, 'views': {}}
    for p in PARAMETERS:
        rate = train[f'{p}_rate'].dropna()
        results['jump_limits'][p] = [float(rate.quantile(1-review['jump_quantile'])), float(rate.quantile(review['jump_quantile']))]
    for view, cols in (('point', list(PARAMETERS)), ('context', contextual)):
        x = train.loc[eligibility(train, view), cols]
        val = validation.loc[eligibility(validation, view), cols]
        if len(x) < 100 or len(val) < 100:
            continue
        model = make_pipeline(SimpleImputer(strategy='median'), IsolationForest(n_estimators=100, max_samples=1024, random_state=42, n_jobs=2))
        model.fit(x)
        cutoff = np.quantile(-model.score_samples(val), 1-review['anomaly_review_fraction'])
        results['views'][view] = {'model': model, 'features': cols, 'cutoff': float(cutoff), 'validation_rows': len(val)}
    return results


def score_anomaly(clean, features, bundle, policy):
    operational = policy['operational_thresholds']
    flags = {}
    for p in PARAMETERS:
        rates = features[f'{p}_rate']
        lower, upper = (bundle or {}).get('jump_limits', {}).get(p, (-np.inf, np.inf))
        flags[p] = {
            'invalid': clean[f'{p}_qa'].eq('INVALID'),
            'missing': clean[f'{p}_qa'].eq('MISSING'),
            'sudden_decrease': rates.lt(min(0, lower)),
            'sudden_increase': rates.gt(max(0, upper)),
            'potentially_stuck': features[f'{p}_flat_minutes'].ge(policy['engineering_review']['flatline_minutes']),
        }
        if p in operational:
            violation = outside(clean[p], operational[p])
            flags[p]['operational_violation'] = violation
            flags[p]['persistent_violation'] = (violation.groupby(clean.segment).transform(
                lambda v: v.astype(int).rolling(policy['confirm_readings']).sum()).eq(policy['confirm_readings']))
    output = {}
    for view, record in (bundle or {}).get('views', {}).items():
        eligible = eligibility(features, view)
        scores = np.full(len(features), np.nan)
        if eligible.any():
            scores[eligible.to_numpy()] = -record['model'].score_samples(features.loc[eligible, record['features']])
        output[view] = {'scores': scores, 'flagged': scores > record['cutoff']}
    return flags, output
