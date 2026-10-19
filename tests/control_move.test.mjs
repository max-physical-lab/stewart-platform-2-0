// Move mode's Go (web/control/move.js) on a fake DOM: Go waits for a collision-free verdict, sends the
// target at the speed slider's share, and its status line follows the host (planned, progress, way out).
// Tests marked `todo` are the audit's A39 findings, not yet fixed (batch B6): they run, report, and
// pass the suite until the page does them right; drop the `todo` then.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { movePanel } = await import('../web/control/move.js');

const TARGET = [1, 2, 3, 0, 0, 0];

function make({ connected = true } = {}) {
  const calls = { sent: [], checks: 0 };
  const m = movePanel({
    running: () => connected,
    go: (target, speed) => calls.sent.push([target, speed]),
    getTarget: () => TARGET,
    check: () => { calls.checks += 1; },
  });
  const [speed, goButton] = [m.tail[0].children[0], m.tail[1]];
  const [status, info] = m.notes;
  return {
    m, calls, speed, info,
    go: () => goButton.dispatch('click'),
    line: () => status.textContent,
    tone: () => status.className.trim().split(' ').pop(),
  };
}

test('Go on a clear target sends it at the slider\'s share of the fastest move', () => {
  const t = make();
  t.m.verdict('clear');
  t.go();
  assert.deepEqual(t.calls.sent, [[TARGET, 0.6]]); // the default, 60 %
  assert.equal(t.line(), 'planning…');
  t.speed.value = 35;
  t.speed.dispatch('input');
  assert.equal(t.m.tail[0].children[1].textContent, '35 %');
  t.go();
  assert.deepEqual(t.calls.sent.at(-1), [TARGET, 0.35]);
  assert.equal(t.calls.checks, 0); // the verdict was there: no new check
});

test('a colliding or unreachable target is not sent, and says why', () => {
  const t = make();
  t.m.verdict('collides');
  t.go();
  assert.equal(t.calls.sent.length, 0);
  assert.match(t.line(), /collides/);
  assert.equal(t.tone(), 'bad');
  t.m.verdict('unreachable');
  t.go();
  assert.equal(t.calls.sent.length, 0);
  assert.equal(t.line(), 'the target is unreachable');
});

test('Go without a verdict checks first and goes when the target comes back clear', () => {
  const t = make();
  t.go();
  assert.equal(t.calls.checks, 1);
  assert.equal(t.line(), 'checking the target…');
  assert.equal(t.calls.sent.length, 0);
  t.m.verdict('clear'); // the answer: the waiting Go runs
  assert.deepEqual(t.calls.sent, [[TARGET, 0.6]]);
  t.m.verdict('clear'); // a later answer does not send again
  assert.equal(t.calls.sent.length, 1);
});

test('a target found to collide while Go waited is not sent', () => {
  const t = make();
  t.go();
  t.m.verdict('collides');
  assert.equal(t.calls.sent.length, 0);
  assert.match(t.line(), /collides/);
});

test('not connected: nothing is sent and the line says so', () => {
  const t = make({ connected: false });
  t.m.verdict('clear');
  t.go();
  assert.equal(t.calls.sent.length, 0);
  assert.equal(t.line(), 'not connected to the host');
  assert.equal(t.tone(), 'bad');
});

test('planned: the plan\'s times and what binds it; progress follows the move to arrival', () => {
  const t = make();
  t.m.planned({ T: 1.234, Tmin: 0.8, binding: { kind: 'speed', leg: 2 } });
  assert.equal(t.info.textContent, 'T 1234 ms (fastest 800 ms, speed limit, leg 2)');
  assert.match(t.line(), /^moving\s+0 %$/);
  t.m.progress({ progress: 0.42 }, null);
  assert.match(t.line(), /^moving\s+42 %$/);
  t.m.progress(null, null); // the move is over
  assert.equal(t.line(), 'arrived');
  assert.equal(t.tone(), 'ok');
  t.m.planned({ T: 0, Tmin: 0, binding: null });
  assert.match(t.info.textContent, /already there\)$/);
});

test('a way out being certified shows its stage and percent in place of the move', () => {
  const t = make();
  t.m.progress(null, { stage: 'the straight line', percent: 40 });
  assert.equal(t.line(), 'planning way out… 40 % (the straight line)');
  t.m.progress(null, { percent: null });
  assert.equal(t.line(), 'planning way out…  (starting)');
});

test('a refused Go and a mode change clear what waits and what is shown', () => {
  const t = make();
  t.go(); // waiting for the verdict
  t.m.failed('a move is already running');
  assert.equal(t.line(), 'a move is already running');
  assert.equal(t.tone(), 'bad');
  t.m.verdict('clear'); // the refused Go does not wait any more
  assert.equal(t.calls.sent.length, 0);
  t.m.planned({ T: 1, Tmin: 1, binding: null });
  t.m.cancel();
  assert.equal(t.line(), '');
  assert.equal(t.info.textContent, '');
  t.m.progress(null, null); // nothing planned: nothing arrives
  assert.equal(t.line(), '');
});

test('A39: another page\'s move leaves this page\'s Move card at "moving N %" for good', { todo: 'audit A39 (B6)' }, () => {
  const t = make();
  t.m.progress({ progress: 0.5 }, null); // a frame of a move this page did not plan
  assert.match(t.line(), /moving/);
  t.m.progress(null, null); // it ended
  assert.doesNotMatch(t.line(), /moving/);
});

test('A39: a verdict that goes away takes the waiting Go with it and its "checking" line', { todo: 'audit A39 (B6)' }, () => {
  const t = make();
  t.go();
  assert.equal(t.line(), 'checking the target…');
  t.m.verdict(null); // the target changed: no verdict, the Go is dropped
  assert.notEqual(t.line(), 'checking the target…');
});
