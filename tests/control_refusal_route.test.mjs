import { WINDOWS } from '../web/control/plan.js';
// Round 3 item 6: a refused mode is announced once, on Now (assertive); the top bar keeps the mode's state (its lock, polite) and says
// nothing of the refusal. The console's other refusals say on the bar (a rate); a refused pause also shows on the pause control.
import assert from 'node:assert/strict';
import test from 'node:test';
import { consoleRefusal, makeRefusals } from 'hwc/control/refusals.js';

const recorder = () => {
  const calls = [];
  const handler = consoleRefusal({
    say: (t) => calls.push(['say', t]),
    alert: (t) => calls.push(['alert', t]),
    pauseFailed: () => calls.push(['pauseFailed']),
  });
  return { calls, handler };
};

test('a refused mode is announced once: on Now, not on the bar', () => {
  const { calls, handler } = recorder();
  handler('not connected', null, 'mode');
  assert.deepEqual(calls, [['alert', 'not connected']], 'one announcement, on Now only');
});

test('a rate (timescale) refusal is said on the bar only', () => {
  const { calls, handler } = recorder();
  handler('rate: out of range', 'timescale', 'sim.timescale');
  assert.deepEqual(calls, [['say', 'rate: out of range']]);
});

test('a refused pause is said on the bar and shown on the pause control', () => {
  const { calls, handler } = recorder();
  handler('pause refused', 'pause', 'sim.pause');
  assert.deepEqual(calls, [['say', 'pause refused'], ['pauseFailed']]);
});

test('through the router: a refused mode reaches the console owner and is announced once (not also by the fallback)', () => {
  const { calls, handler } = recorder();
  const refusals = makeRefusals({
    registry: WINDOWS, windows: new Map([['console', { refused: handler }]]),
    fallback: (t) => calls.push(['fallback', t]),
    mode: () => 'idle',
    shown: () => true,
  });
  refusals.refused({ re: 'mode', widget: 'bar.modes', message: 'out of reach', action: undefined, ask: null });
  assert.deepEqual(calls, [['alert', 'out of reach']], 'exactly one announcement');
});
