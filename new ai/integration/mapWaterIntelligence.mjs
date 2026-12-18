/**
 * Adapter for a Fiscycle BFF or dashboard. Pass the authorized pool ID selected
 * by the backend. It only maps data emitted by the Water AI service.
 */
const parameters = ['ph', 'temperature', 'turbidity', 'tds'];

function target(risk, parameter, horizon) {
  return Array.isArray(risk)
    ? risk.find((row) => row.parameter === parameter && row.horizon_minutes === horizon)
    : risk?.[parameter]?.[String(horizon)];
}

export function mapWaterIntelligence(raw, poolId, horizon = 30) {
  if (![30, 60, 120].includes(horizon)) throw new RangeError('Horizon tidak tersedia');
  if (raw.pool_id !== poolId) throw new Error('Respons berasal dari kolam yang berbeda');
  const policy = raw.risk_policy;
  if (!policy || !raw.forecast_trajectory || !raw.anomaly?.parameters || !raw.risk) {
    throw new Error('Skema Water AI 3.1 tidak lengkap');
  }
  const dataQuality = typeof raw.data_quality === 'string' ? raw.data_quality : raw.data_quality?.status;
  const archive = raw.mode === 'historical_replay';
  const stale = !archive && (raw.delivery_freshness?.status === 'STALE' || dataQuality === 'STALE');
  const overall = target(raw.risk, 'overall', horizon);
  const sensors = parameters.map((parameter) => {
    const anomaly = raw.anomaly.parameters[parameter];
    const trajectory = raw.forecast_trajectory[parameter];
    const risk = target(raw.risk, parameter, horizon);
    if (!anomaly || !trajectory || trajectory.points.length !== 40 ||
        trajectory.points.some((point, index) => point.horizon_minutes !== (index + 1) * 3) || !risk) {
      throw new Error(`Respons tidak lengkap untuk ${parameter}`);
    }
    if (risk.threshold_policy_version !== policy.version) throw new Error('Versi policy risiko berbeda');
    const threshold = policy.thresholds?.[parameter] ?? null;
    if (threshold && risk.threshold &&
        ['minimum','maximum','margin','unit'].some((key) => threshold[key] !== risk.threshold[key])) {
      throw new Error(`Ambang tidak konsisten untuk ${parameter}`);
    }
    return {
      parameter, unit: trajectory.unit, threshold, anomaly,
      points: stale ? [] : trajectory.points.filter((point) => point.horizon_minutes <= horizon),
      forecastSummary: stale ? null : trajectory.summaries?.[String(horizon)] ?? null,
      risk: stale ? null : risk,
    };
  });
  if (!overall || overall.threshold_policy_version !== policy.version) {
    throw new Error('Indikator keseluruhan tidak konsisten dengan policy');
  }
  return {
    poolId, horizon, release: raw.release_version, observedAt: raw.observed_at,
    provenance: archive ? 'historical_replay' : stale ? 'stale_snapshot' : raw.provenance,
    dataQuality: stale ? 'STALE' : dataQuality, policyVersion: policy.version,
    operationalRiskEnabled: false,
    overallRisk: stale ? null : overall, sensors,
  };
}
