"""Post-freeze comparison checks and review figures for Water V2.1."""
import argparse
from pathlib import Path
import json

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import joblib

from optimize_water_v21 import inputs
from app.water_v2.events_v21 import detect
from water_v2_experiment import source_data, split_data, write_json


def anomaly_agreement(run, source):
    bundle = joblib.load(run/'bundle.joblib')
    old, config = bundle['policy'], bundle['optimized_policy']
    blocks = split_data(source_data(source))
    output = {}
    for name in ('selection','calibration','test'):
        clean, base, enhanced = inputs(blocks[name],old)
        flags, forests = detect(clean,base,enhanced,bundle['anomaly'],old,config)
        point,context = (forests[k]['flagged'] for k in ('point','context'))
        temporal = np.logical_or.reduce([flags[p]['unusual_temporal'].to_numpy() for p in flags if p!='multivariate'])
        output[name] = {'point_flags':int(point.sum()),'context_flags':int(context.sum()),'both_forests':int((point&context).sum()),
                        'point_only':int((point&~context).sum()),'context_only':int((context&~point).sum()),
                        'any_temporal_rule':int(temporal.sum()),'temporal_and_dual_forest':int((temporal&point&context).sum())}
    write_json(run/'anomaly_agreement.json',output)


def review(run, previous, source):
    key = ['parameter','horizon','origin_at','target_at']
    new = pd.read_csv(run/'forecast_test_predictions.csv')
    old = pd.read_csv(previous/'forecast_test_predictions.csv')
    joined = new.merge(old[key+['actual','prediction']],on=key,suffixes=('','_recorded'),validate='one_to_one')
    assert len(new)==len(old)==len(joined)
    assert np.allclose(joined.actual,joined.actual_recorded,atol=1e-10)
    assert np.allclose(joined.previous,joined.prediction_recorded,atol=1e-9)
    old_band = pd.read_csv(previous/'forecast_test.csv').query("portion == 'all'").set_index(['parameter','horizon'])
    measures = []
    for (parameter,h), frame in joined.groupby(['parameter','horizon'],sort=False):
        err = (frame.prediction-frame.actual).abs()
        prior = (frame.previous-frame.actual).abs()
        measures.append(dict(parameter=parameter,horizon=h,n=len(frame),previous_median_ae=prior.median(),
                             optimized_median_ae=err.median(),previous_interval_mean_width=2*old_band.loc[(parameter,h),'interval_radius'],
                             optimized_interval_mean_width=2*frame.interval_radius.mean(),
                             frac_actual_equals_current=float(frame.actual.eq(frame.persistence).mean()),
                             benchmark_actual_p10=frame.actual.quantile(.1),benchmark_actual_p90=frame.actual.quantile(.9)))
    pd.DataFrame(measures).to_csv(run/'forecast_error_review.csv',index=False)
    f = pd.read_csv(run/'forecast_benchmark.csv').query("portion == 'all'")
    for row in f.itertuples():
        x = joined.loc[joined.parameter.eq(row.parameter)&joined.horizon.eq(row.horizon)]
        assert len(x)==row.n and np.isclose((x.prediction-x.actual).abs().mean(),row.optimized_mae)
    fig,axes = plt.subplots(2,1,figsize=(12,7),layout='constrained',sharex=True)
    positions = np.arange(len(f))
    axes[0].bar(positions-.2,f.previous_skill_pct,.4,label='V2.0')
    axes[0].bar(positions+.2,f.optimized_skill_pct,.4,label='V2.1')
    axes[0].axhline(0,color='black',lw=.7)
    axes[0].set_ylabel('Skill MAE vs persistence (%)')
    axes[0].legend()
    axes[1].bar(positions-.2,f.previous_interval_coverage*100,.4)
    axes[1].bar(positions+.2,f.interval_coverage*100,.4)
    axes[1].axhline(90,color='black',ls='--',lw=.7,label='Nominal')
    axes[1].set_ylabel('Cakupan interval (%)')
    axes[1].set_xticks(positions,[f'{r.parameter}\n{r.horizon} m' for r in f.itertuples()])
    axes[1].legend()
    fig.suptitle('Pasangan identik · benchmark yang sudah pernah dilihat')
    fig.savefig(run/'forecast_comparison.png',dpi=150)
    plt.close(fig)
    raw = pd.read_csv(source)
    split = [raw.iloc[:18153],raw.iloc[18153:20098],raw.iloc[20098:22043],raw.iloc[22043:]]
    cols = ['ph','temperature','tds','turbidity','ph_noise_mv']
    block = []
    for name,data in zip(('train','selection','calibration','observed_benchmark'),split,strict=True):
        wib = pd.to_datetime(data.created_at,utc=True,format='mixed').dt.tz_convert('Asia/Jakarta')
        for p in cols:
            d = data[p].dropna()
            block.append(dict(period=name,parameter=p,n=len(d),missing=int(data[p].isna().sum()),
                              median=d.median(),p10=d.quantile(.1),p90=d.quantile(.9),
                              median_day=data.loc[wib.dt.hour.between(8,17),p].median(),
                              median_night=data.loc[~wib.dt.hour.between(8,17),p].median()))
    pd.DataFrame(block).to_csv(run/'regime_and_temporal_review.csv',index=False)
    summary = {'matching_forecast_pairs':len(joined),'targets':len(f),'old_and_new_use_identical_actuals':True,
               'benchmark':'PREVIOUSLY_OBSERVED_BENCHMARK'}
    (run/'comparison_verification.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    anomaly_agreement(run,source)
    print(summary)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--previous-reports',type=Path,default=Path('reports'))
    parser.add_argument('--csv',type=Path,default=Path('data/data_control.csv'))
    args = parser.parse_args()
    review(args.run,args.previous_reports,args.csv)
