// The replay page's kinds (web/replay/kinds.js): the kind of a run, the generic fallback that never throws,
const { endedWord } = await import('../web/control/routinefacts.js');
// a known kind's own failure said on the facts line, the script kind without metrics, and the tape-legs kind's six legs.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './dom.mjs';

install();
const { kindOf, loadRun, frameRun, statLine } = await import('../web/replay/kinds.js');
const ui = await import('../web/control/ui.js');

const text = (n) => n.textContent;
function parts(extra = {}) {
  const box = ui.el('div', {});
  return {
    ghost: { place() {}, visible() {} }, plot: { root: { hidden: false }, load() {}, at() {}, loadImu() {} }, showEst: { get: () => true },
    word: ui.el('div', {}), say: ui.el('div', {}), now: ui.el('div', {}), facts: ui.el('div', {}), right: box,
    state: {}, makeBall: () => ({ showEstimate() {}, set() {}, estimate() {}, dispose() {} }), showWall: () => null, ...extra,
  };
}
const ctx = { v: { render() {} }, rig: {} };
const sixOf = (x) => [x, x, x, x, x, x];

test('a run without meta.kind is a sim-ball run; a tape-legs run says so', () => {
  assert.equal(kindOf({ meta: {} }), 'sim-ball');
  assert.equal(kindOf({}), 'sim-ball');
  assert.equal(kindOf({ meta: { kind: 'tape-legs' } }), 'tape-legs');
});

test('an unknown kind falls back to generic: it shows the label and how it ended, and does not throw', () => {
  const p = parts();
  const run = { label: 'a future kind', t: [0, 1], meta: { kind: 'mystery', ended: 'done' } };
  assert.equal(loadRun(run, ctx, p), undefined);
  assert.equal(text(p.say), 'a future kind');
  assert.equal(text(p.facts), 'mystery · Finished');
  assert.doesNotThrow(() => frameRun({ t: 0, extra: {} }, run, p));  // no setpoint: nothing drawn, no error
  assert.doesNotThrow(() => frameRun({ t: 0, extra: { setpoint: sixOf(0), setpoint_joints: [] } }, run, p));
});

test('a script kind needs no metrics: its facts are the script and how it ended, in words, not its parameters', () => {
  const p = parts();
  const run = { label: 'excite', t: [0, 1], meta: { kind: 'script', script: 'excite', params: { secs: 1.5 }, ended: 'done' } };
  loadRun(run, ctx, p);
  assert.equal(text(p.facts), 'excite · Finished');
  assert.equal(p.plot.root.hidden, true);
});

test('a script-kind run whose meta has no script/params says how it ended, never undefined (#1704)', () => {
  const p = parts();
  const run = { label: 'imu992-1214-100125-s8-slip', t: [0, 1], meta: { kind: 'script', ended: 'fault' } };
  loadRun(run, ctx, p);
  assert.equal(text(p.facts), 'Fault');
  assert.equal(text(p.facts).includes('undefined'), false);
});

test('a real machine is called real: its board\'s serial stays in the file', () => {
  const p = parts();
  loadRun({ label: 'real:sn:12AB machine: first drop', t: [0, 1], meta: { kind: 'script', script: 'x', machine: 'real:sn:12AB', ended: 'done' } }, ctx, p);
  assert.equal(text(p.say), 'first drop');
  assert.equal(text(p.facts), 'real · x · Finished');
});

test('how a run ended, from the host\'s own words: a fault is never told as a run that stopped early', () => {
  const said = {
    done: 'Finished', stopped: 'Stopped', limit: null, ended: null, off: null,
    'because the machine left `on`: fault': 'Fault', 'because the machine left `on`: stopped': 'Stopped',
    'guard trip: leg 2 current': 'Fault', 'the G474 holds after a host silence (hold 3): the motion is abandoned, and a new motion ends the hold': 'Fault',
    'the camera stopped: camd closed the socket': 'Fault',
    'off its path by 8.4 mm, first 4.1 s in': 'Off its path by 8.4 mm', 'something else': 'Stopped early',
  };
  for (const [ended, word] of Object.entries(said)) assert.equal(endedWord(ended), word, ended);
});

test('a session kind lists its event log beside the playhead: the last event the playhead has passed is marked, one panel per run', () => {
  const p = parts();
  const events = [{ t: 0, kind: 'rec_start', name: 's1' }, { t: 1.5, kind: 'mode', mode: 'script' }, { t: 3, kind: 'rec_end', ended: 'ended' }];
  const run = { label: 'a session', t: [0, 3], meta: { kind: 'session', machine: 'emu', ended: 'ended', events, events_dropped: 0 } };
  assert.equal(kindOf(run), 'session');
  loadRun(run, ctx, p);
  assert.equal(text(p.facts), 'emu · 3 events');
  assert.equal(p.plot.root.hidden, true);
  const items = () => [...p.right.querySelectorAll('li')];
  assert.equal(items().length, 3);
  const at = (t) => frameRun({ t, extra: { setpoint: sixOf(0), setpoint_joints: [] } }, run, p);
  at(0.2);
  assert.deepEqual(items().map((li) => li.getAttribute('aria-current')), ['true', null, null]);
  at(2);
  assert.deepEqual(items().map((li) => li.getAttribute('aria-current')), [null, 'true', null]);
  loadRun(run, ctx, p);  // the same run again (the list is rebuilt, not doubled)
  assert.equal(p.right.querySelectorAll('li').length, 3);
});

test('a known kind whose own load fails says so on the facts line and does not throw', () => {
  const p = parts();
  const bad = { label: 'broken', t: undefined, meta: { kind: 'tape-legs' } };
  const err = console.error;
  console.error = () => {};
  try {
    assert.doesNotThrow(() => loadRun(bad, ctx, p));
  } finally {
    console.error = err;
  }
  assert.match(text(p.facts), /^tape-legs: /);
});

test('the tape-legs kind plots six legs; the worst one is highlighted and its bar is its error over the scale', () => {
  const p = parts();
  const run = { label: 'a tape', t: [0, 0.005, 0.01], meta: { kind: 'tape-legs', drawn: 'verified crank mapping', crank_check_deg: 0,
    machine: 'emu', stat: { slow: false, delay_ms: 12, rms: 0.1 }, lossy: false } };
  loadRun(run, ctx, p);
  assert.equal(p.state.legs.rows.length, 6);
  assert.match(text(p.facts), /verified crank mapping/);
  const s = { t: 0.005, ended: false, extra: { setpoint: sixOf(0), setpoint_joints: [], theta_cmd: sixOf(16), theta_read: sixOf(16.1),
    err: [0, 0, 0.2, 0, 0, 0.1] } };
  frameRun(s, run, p);
  assert.equal(p.state.legs.rows[2].bar.style.width, '40%');  // 0.2° over a 0.5° scale
  assert.match(text(p.now), /worst leg 2/);
  assert.match(text(p.state.legs.rows[2].line), /leg 2 .*cmd .*16\.00.*err .*0\.200/);  // (num() pads its fields)
});

test('a run with no kind takes the sim-ball path and names the run', () => {
  const p = parts();
  const run = { label: 'ball run', t: [0, 1], extra: { truth: [[0, 0]], est: [[0, 0]] },
    meta: { metrics: { settle: null, max_r: 3, peak_tilt: 1, hop: 0.1, lost: false, hits: undefined, end: 'done' }, plate_top: 1, frames: [],
      target: [0, 0], settle_mm: 5 } };
  loadRun(run, ctx, p);
  assert.equal(text(p.say), 'ball run');
  assert.match(text(p.facts), /settled never/);
});

test('a failed stat is named as failed, not as a run too slow for a delay', () => {
  assert.equal(statLine({ error: "ValueError('1 of 40 tick times are not finite')" }), "stat failed: ValueError('1 of 40 tick times are not finite')");
  assert.equal(statLine({ slow: true }), 'too slow for a delay');
  assert.equal(statLine(undefined), 'no stat');
});
