// The Stop's outcome on the Calibrate card (the host's job_stopped, a window event routed by the registry's owner table): the card's
// assertive line says 'Job stopped at <stage>. Calibration <not written | rev a -> b>.', is never timed out, stays through the polls
// of the job that was stopped, and clears when the next job starts. Through the real panel (calibratePanel), as the page binds it.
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
const { route } = await import('../web/control/window/defineWindow.js');
const { rowOf: rowOfVerb } = await import('../web/control/verbmsg.js');

const open = () => createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOfVerb }));

// the card as the page builds it: the panel's desk body; the outcome line found by its class (cal-outcome)
function panel() {
  let body = [];
  const desk = { add: (o) => { body = o.body; return { root: {}, body: o.body, show() {} }; } };
  const p = calibratePanel(desk, { send: () => {}, gate: open() });
  const all = () => body.flatMap((n) => [n, ...(n.querySelectorAll ? [...n.querySelectorAll('*')] : [])]);
  const outcome = () => all().find((n) => n.classList?.contains('cal-outcome'));
  return { p, outcome };
}
const RUNNING = (jid) => ({ jid, state: 'running', stage: 'lens fit', fraction: 0.4, log: [] });
const STOPPED = (jid) => ({ jid, state: 'stopped', stage: 'lens fit', fraction: 0.4, log: [] });
const report = (over = {}) => ({ type: 'job_stopped', message: 'the host words', job: 'cal-13', stage: 'lens fit', written: true, rev_before: 7, rev_after: 8, ...over });

test('a job_stopped event is routed to the Calibrate window by the registry (no switch on the page)', () => {
  assert.equal(route('job_stopped'), 'calibrate');
});

test('a Stop that wrote the calibration file says the stage and the rev change, assertive', () => {
  const { p, outcome } = panel();
  p.stopped(report());
  assert.equal(outcome().textContent, 'Job stopped at lens fit. Calibration rev 7 -> 8.');
  assert.equal(outcome().getAttribute('role'), 'alert', 'the outcome of a Stop is announced once: assertive');
});

test('a Stop that wrote nothing says not written; before the first stage says so', () => {
  const { p, outcome } = panel();
  p.stopped(report({ stage: null, written: false, rev_before: 7, rev_after: 7 }));
  assert.equal(outcome().textContent, 'Job stopped before its first stage. Calibration not written.');
  p.stopped(report({ stage: 'recording', written: false, rev_before: null, rev_after: null }));
  assert.equal(outcome().textContent, 'Job stopped at recording. Calibration not written.');
});

test('the line stays through the polls of the job that was stopped (no timer clears it)', () => {
  const { p, outcome } = panel();
  p.active(true);
  p.stopped(report());
  p.reply({ type: 'cal', action: 'job', data: STOPPED('cal-13') });
  p.reply({ type: 'cal', action: 'job', data: STOPPED('cal-13') });
  assert.equal(outcome().textContent, 'Job stopped at lens fit. Calibration rev 7 -> 8.');
  p.active(false);
});

test('a poll that still shows the stopped job as running does not clear the line (a stale reply)', () => {
  const { p, outcome } = panel();
  p.active(true);
  p.stopped(report());
  p.reply({ type: 'cal', action: 'job', data: RUNNING('cal-13') });
  assert.equal(outcome().textContent, 'Job stopped at lens fit. Calibration rev 7 -> 8.');
  p.active(false);
});

test('the next job starting clears the line: the stopped job has ended, and a running job is another one', () => {
  const { p, outcome } = panel();
  p.active(true);
  p.stopped(report());
  p.reply({ type: 'cal', action: 'job', data: STOPPED('cal-13') });
  p.reply({ type: 'cal', action: 'job', data: RUNNING('cal-14') });
  assert.equal(outcome().textContent, '');
  p.active(false);
});

test('a lens record of the same name, started again after its Stop, clears the line too', () => {
  const { p, outcome } = panel();
  p.active(true);
  p.stopped(report({ job: 'lens-a', stage: 'recording', written: false, rev_before: null, rev_after: null }));
  p.reply({ type: 'cal', action: 'job', data: STOPPED('lens-a') });
  p.reply({ type: 'cal', action: 'job', data: RUNNING('lens-a') });
  assert.equal(outcome().textContent, '');
  p.active(false);
});
