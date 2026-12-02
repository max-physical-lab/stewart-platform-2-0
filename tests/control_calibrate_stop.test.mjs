// The Calibrate card's Stop (issue #194): the host's calrun job.stop, for the calibration job and the lens record. Through the real panel
// (calibratePanel): the cal.job reply shows the Stop while a job runs, a press sends the verb (its ask), the host's reply shows it (the
// confirm entry is by: reply), a refusal is the sticky cue (stopcue.js), the row's widget routes it to the Calibrate window, and a Stop
// is never locked (the gate's stop rule), whatever the page holds.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0;
useVerbRows();
const { calibratePanel } = await import('../web/control/calibrate/panel.js');
const { createGate } = await import('../web/control/gate/gate.js');
const { inflight } = await import('../web/control/proto/inflight.js');
const { makeStopCues } = await import('../web/control/stopcue.js');
const { route } = await import('../web/control/window/defineWindow.js');
const { rowOf: rowOfVerb } = await import('../web/control/verbmsg.js');

const KEY = 'calrun.job.stop';
const RUNNING = { jid: 'j1', state: 'running', stage: 'zero', fraction: 0.4, log: [] };
const DONE = { jid: 'j1', state: 'done', stage: null, fraction: 1, log: [] };

// the card as the page builds it: the panel's desk body, and the Stop found by its tag (data-verb)
function panel(gate) {
  const sent = [];
  let body = [];
  const desk = { add: (o) => { body = o.body; return { root: {}, body: o.body, show() {} }; } };
  const p = calibratePanel(desk, { send: (m) => sent.push(m), gate });
  const stop = () => body.flatMap((n) => [n, ...(n.querySelectorAll ? [...n.querySelectorAll('*')] : [])])
    .find((n) => n.getAttribute?.('data-verb') === KEY);
  return { p, sent, stop };
}
const open = () => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOfVerb }));
const locked = (b) => b.getAttribute('aria-disabled') === 'true';

test('the Stop is shown while a job runs (the cal.job reply), and hidden when none does', () => {
  const { p, stop } = panel(open());
  p.active(true);
  assert.equal(stop().hidden, true, 'no job: no Stop');
  p.reply({ type: 'cal', action: 'job', data: RUNNING });
  assert.equal(stop().hidden, false, 'a job runs: the Stop shows');
  p.reply({ type: 'cal', action: 'job', data: DONE });
  assert.equal(stop().hidden, true, 'the job is done: no Stop');
  p.active(false);
});

test('a press sends the host\'s calrun job.stop, and the host\'s reply shows it (the confirm entry is by: reply)', () => {
  const { p, sent, stop } = panel(open());
  p.active(true);
  p.reply({ type: 'cal', action: 'job', data: RUNNING });
  stop().click();
  const m = sent.findLast((x) => x.type === 'calrun' && x.action === 'job.stop');
  assert.ok(m, 'the press sends calrun job.stop');
  assert.equal(inflight.get(KEY).state, 'asking', 'asking until the host answers');
  p.reply({ type: 'calrun', action: 'job.stop', ok: true, data: DONE });
  assert.equal(inflight.get(KEY).state, 'shown', 'the host\'s reply shows the Stop');
  p.active(false);
});

test('a Stop is never locked: a paused page, a lease another page holds, a machine that is on still lets it through', () => {
  const gate = createGate(() => ({ up: true, paused: true, off: false, state: 'on', lead: 'other page', readiness: null, row: rowOfVerb }));
  const { p, stop } = panel(gate);
  p.active(true);
  p.reply({ type: 'cal', action: 'job', data: RUNNING });
  assert.equal(locked(stop()), false, 'the Stop is clickable under the gate');
  p.active(false);
});

test('a host refusal of the Stop is its sticky cue (Calibration Stop refused: …), not a line', () => {
  const cues = makeStopCues(inflight); // the page's cue store: it records what happens after it is made
  const { p, sent, stop } = panel(open());
  p.active(true);
  p.reply({ type: 'cal', action: 'job', data: RUNNING });
  stop().click();
  const ask = sent.findLast((x) => x.action === 'job.stop').ask;
  inflight.refuse('calrun', 'job.stop', {}, ask, 'no calibration job is running');
  assert.equal(inflight.get(KEY).state, 'refused');
  assert.deepEqual(cues.list(), ['Calibration Stop refused: no calibration job is running']);
  p.active(false);
});

test('the row\'s widget routes the Stop\'s refusal to the Calibrate window', () => {
  assert.equal(route('calrun', 'job.stop', 'cal-job-stop'), 'calibrate');
});
