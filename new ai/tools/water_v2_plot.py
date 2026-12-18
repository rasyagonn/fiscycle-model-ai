"""Export read-only review figures from a completed Water V2 run."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True, type=Path)
    parser.add_argument('--csv', required=True, type=Path)
    args = parser.parse_args()
    meta = json.loads((args.run/'freeze.json').read_text(encoding='utf-8'))
    raw = pd.read_csv(args.csv)
    raw['wib'] = pd.to_datetime(raw.created_at,format='mixed',utc=True).dt.tz_convert('Asia/Jakarta')
    window = raw.loc[raw.wib.between(pd.Timestamp('2026-11-18',tz='Asia/Jakarta'),
                                    pd.Timestamp('2026-11-21',tz='Asia/Jakarta'))].set_index('wib')
    if window.index.max() > pd.Timestamp(meta['split']['train']['last_utc']):
        raise ValueError('Sensor transition figure is restricted to training data')
    hourly = window[['ph_noise_mv','ph_mv','ph']].resample('h').median()
    fig, axes = plt.subplots(3,1,figsize=(10,7),sharex=True,layout='constrained')
    for ax, name in zip(axes, hourly.columns, strict=True):
        ax.plot(hourly.index.tz_localize(None),hourly[name],lw=1.5)
        ax.axvline(pd.Timestamp('2026-11-19 13:00'),ls='--',color='grey',label='Batas ablation')
        ax.set_ylabel(name)
        ax.grid(alpha=.2)
    axes[0].legend()
    axes[0].set_title('Perubahan karakter pengukuran pH · median per jam pada train')
    axes[-1].set_xlabel('WIB')
    fig.savefig(args.run/'ph_regime_train.png',dpi=160)
    plt.close(fig)

    df = pd.read_csv(args.run/'forecast_test_predictions.csv')
    df['target_wib'] = pd.to_datetime(df.target_at,format='mixed',utc=True).dt.tz_convert('Asia/Jakarta').dt.tz_localize(None)
    fig, axes = plt.subplots(4,3,figsize=(15,10),layout='constrained',sharex=True)
    for ax, ((parameter, horizon), g) in zip(axes.flat,df.groupby(['parameter','horizon'],sort=False),strict=True):
        if parameter=='temperature':
            ax.plot(g.target_wib,g.persistence,alpha=.55,lw=.7,label='Persistence',color='#578b56')
        ax.plot(g.target_wib,g.actual,alpha=.8,lw=.8,label='Aktual',color='#19436c')
        ax.plot(g.target_wib,g.prediction,alpha=.75,lw=.8,label='Prediksi beku',color='#ce572b')
        ax.set_title(f'{parameter} · {horizon} menit')
        ax.grid(alpha=.15)
    fig.legend(*axes[1,0].get_legend_handles_labels(),loc='outside upper center',ncols=3)
    fig.supxlabel('Waktu pengukuran target (WIB). Hanya pasangan valid pada holdout.')
    fig.savefig(args.run/'forecast_holdout.png',dpi=150)
    plt.close(fig)


if __name__=='__main__':
    main()
