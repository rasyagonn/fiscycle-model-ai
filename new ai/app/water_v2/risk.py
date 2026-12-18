"""Persistent episode onset labeling with conservative negative coverage."""
import numpy as np
import pandas as pd

from .data import HORIZONS, PARAMETERS, outside


def parameter_labels(clean, parameter, limits, horizon, policy):
    """Input is one chronological split. An episode is confirmed by consecutive readings.

    Exclude ongoing violations at origin, observed or left-censored. A positive can
    survive later censoring if an onset and confirmation are both observed in time.
    A negative requires continuous valid evidence through the horizon, and enough
    additional observations to disambiguate an unconfirmed onset near the edge.
    """
    ts = clean.index
    v = clean[parameter]
    valid = v.notna().to_numpy()
    violation = outside(v, limits).to_numpy()
    confirm = policy['confirm_readings']
    step = pd.Timedelta(seconds=policy['gap_seconds'])
    boundary = clean.segment.ne(clean.segment.shift()).to_numpy() | ~valid
    starts = np.flatnonzero(violation & (np.r_[True, ~violation[:-1]] | boundary))
    ends = np.flatnonzero(violation & np.r_[boundary[1:] | ~violation[1:], True])
    completed = []
    uncertain = []
    for start, end in zip(starts, ends, strict=True):
        left_censored = start == 0 or boundary[start] or not valid[start-1]
        right_censored = end+1 == len(ts) or boundary[end+1]
        if end-start+1 >= confirm and not left_censored:
            completed.append((start, start+confirm-1, end))
        elif left_censored or right_censored:
            uncertain.append(start)
    episode_starts = np.asarray([s for s, _, _ in completed], dtype=int)
    unknowns = np.asarray(uncertain, dtype=int)
    barrier = boundary.astype(int).cumsum()
    stop = ts.searchsorted(ts + pd.Timedelta(minutes=horizon), side='right')
    labels = np.full(len(ts), np.nan)
    for i, hi in enumerate(stop):
        if not valid[i] or violation[i]:
            continue
        j = episode_starts.searchsorted(i+1)
        if j < len(completed):
            onset, confirmed, _ = completed[j]
            if onset < hi and barrier[confirmed] == barrier[i]:
                labels[i] = 1
                continue
        # At least one valid observation at/after the horizon, within continuity range.
        edge = ts.searchsorted(ts[i]+pd.Timedelta(minutes=horizon), side='left')
        if edge == len(ts) or ts[edge] - (ts[i]+pd.Timedelta(minutes=horizon)) > step or barrier[edge] != barrier[i]:
            continue
        uncertain_after = unknowns.searchsorted(i+1)
        if uncertain_after == len(unknowns) or unknowns[uncertain_after] >= hi:
            labels[i] = 0
    episodes = [{'onset': ts[s].isoformat(), 'confirmed_at': ts[c].isoformat(), 'last_violation': ts[e].isoformat(),
                 'observed_duration_minutes': (ts[e]-ts[s]).total_seconds()/60} for s,c,e in completed]
    return pd.Series(labels, index=ts), episodes


def feasibility(clean, policy):
    approved = policy['operational_thresholds']
    results = []
    for h in HORIZONS:
        labels = {}
        episodes = {}
        for p in (*PARAMETERS, 'overall'):
            if p in approved:
                labels[p], episodes[p] = parameter_labels(clean, p, approved[p], h, policy)
            elif p == 'overall' and set(approved) == set(PARAMETERS):
                joined = pd.DataFrame(labels)
                active = pd.concat([outside(clean[key], approved[key]) for key in PARAMETERS], axis=1).any(axis=1)
                labels[p] = pd.Series(np.select([joined.eq(1).any(axis=1), joined.eq(0).all(axis=1)], [1., 0.], default=np.nan), index=clean.index).mask(active)
                merged = []
                for event in sorted((e for rows in episodes.values() for e in rows), key=lambda e: e['onset']):
                    start, end = pd.Timestamp(event['onset']), pd.Timestamp(event['last_violation'])
                    if merged and start <= merged[-1][1]:
                        merged[-1][1] = max(end, merged[-1][1])
                    else:
                        merged.append([start, end])
                episodes[p] = [{'onset': s.isoformat(), 'last_violation': e.isoformat(),
                                'observed_duration_minutes': (e-s).total_seconds()/60} for s,e in merged]
            if p not in labels:
                results.append(dict(parameter=p, horizon=h, status='unavailable', reason='NO_APPROVED_OPERATIONAL_THRESHOLDS',
                                    positive=None, negative=None, independent_episodes=None, unknown=len(clean), unknown_pct=100.0))
                continue
            y = labels[p]
            results.append(dict(parameter=p, horizon=h, status='insufficient_data', reason='NEEDS_INDEPENDENT_EVENT_VALIDATION',
                                positive=int(y.eq(1).sum()), negative=int(y.eq(0).sum()), independent_episodes=len(episodes[p]),
                                unknown=int(y.isna().sum()), unknown_pct=100*float(y.isna().mean()), episodes=episodes[p]))
    return results
