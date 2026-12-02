// web/control/disturb/gesture.js over 88 scripted presses: every command each press sends and every HUD and UI call it makes, in
// order, equals the golden recorded from the gesture before its split (gesture_scenarios_lib.mjs). Regenerate the golden only for a
// deliberate change in what a press sends or shows, and say so in the commit.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { runScenarios } from './gesture_scenarios_lib.mjs';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');

test('88 scripted presses send and show what the gesture did before its split (the golden, recorded from d5adc422)', () => {
  const golden = JSON.parse(readFileSync(new URL('./disturb_gesture_scenarios.golden.json', import.meta.url), 'utf8'));
  const now = runScenarios(attachGesture);
  assert.equal(Object.keys(now).length, 88);
  assert.deepEqual(now, golden);
});
