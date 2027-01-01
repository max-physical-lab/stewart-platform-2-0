// web/control/disturb/gesture.js over 30 scripted presses (3 actions x 10 scripts): every command each press sends and every HUD and
// UI call it makes, in order, equals the golden (gesture_scenarios_lib.mjs). Regenerate the golden (RECORD_GESTURE_GOLDEN=1) only for a
// deliberate change in what a press sends or shows, and say so in the commit.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { runScenarios } from './gesture_scenarios_lib.mjs';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');

const GOLDEN = new URL('./disturb_gesture_scenarios.golden.json', import.meta.url);

test('30 scripted presses send and show what the golden records', () => {
  const now = runScenarios(attachGesture);
  assert.equal(Object.keys(now).length, 30);
  assert.ok(Object.values(now).every((v) => typeof v === 'object'), 'no press threw or went unclaimed');
  if (process.env.RECORD_GESTURE_GOLDEN) writeFileSync(GOLDEN, `${JSON.stringify(now, null, 1)}\n`);
  assert.deepEqual(now, JSON.parse(readFileSync(GOLDEN, 'utf8')));
});
