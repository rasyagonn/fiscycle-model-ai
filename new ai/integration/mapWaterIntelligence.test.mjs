import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { mapWaterIntelligence } from './mapWaterIntelligence.mjs';

const raw = JSON.parse(readFileSync(new URL('../reports/intelligence/demo/predict_all_actual.json', import.meta.url)));
const pool = raw.pool_id;

test('passes through the actual HTTP output at every supported dashboard horizon', () => {
  for (const h of [30,60,120]) {
    const view = mapWaterIntelligence(raw,pool,h);
    assert.equal(view.sensors.length,4);
    for (const sensor of view.sensors) {
      assert.equal(sensor.points.length,h/3);
      assert.equal(sensor.threshold?.maximum,raw.risk_policy.thresholds[sensor.parameter]?.maximum);
      assert.equal(sensor.risk.risk_score,raw.risk[sensor.parameter][String(h)].risk_score);
    }
  }
});

test('does not substitute a browser threshold or map output from another pond', () => {
  assert.throws(() => mapWaterIntelligence(raw,'other-pond'),/berbeda/);
  const inconsistent = structuredClone(raw);
  inconsistent.risk.turbidity['30'].threshold.maximum = 8;
  assert.throws(() => mapWaterIntelligence(inconsistent,pool),/Ambang tidak konsisten/);
});

test('suppresses expired point forecasts and risk in a stale live snapshot', () => {
  const previous = structuredClone(raw);
  previous.mode='shadow';
  previous.risk = Object.values(previous.risk).flatMap((domain) => Object.values(domain));
  previous.delivery_freshness={status:'STALE'};
  const view=mapWaterIntelligence(previous,pool);
  assert.equal(view.overallRisk,null);
  assert.ok(view.sensors.every((sensor) => sensor.risk===null && sensor.points.length===0));
});
