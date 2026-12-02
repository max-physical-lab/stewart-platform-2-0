// The Vision card's busy lock composes with the gate (issue #138): a cal.vision reply that says a measurement runs, or that none does, never
// unlocks Measure, Calibrate or Measure τ while the gate holds them. bindLock (web/control/gate/bind.js) owns the gate's reason; the card's busy
// reason is its `also`, asked after the gate's. Also: a Follow press after a frame change asks for the opposite of what the frame showed.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0;
useVerbRows();
const { visionCal } = await import('../web/control/calibrate/vision.js');
const { createGate, WHY } = await import('../web/control/gate/gate.js');
const { rowOf } = await import('../web/control/verbmsg.js');

const BUSY_WHY = 'a measurement is running';
const IDLE = { live: false, busy: false, trust_px: 2, limit_deg: 0.6, rows: [], last: null, tau: null, progress: null, result: null,
  follow: { on: false, counts: { applied: 0, used: 0 }, events: [] } };
const BUSY = { ...IDLE, busy: true, progress: { job: 'measure', step: 'still', n: 3, k: 1 } };
const FOLLOW_ON = { ...IDLE, follow: { on: true, counts: { applied: 0, used: 0 }, events: [] } };

// a gate whose paused fact the test flips: Measure and Calibrate wait for the pause (their rows are not pausedOk)
let paused = false;
const gate = createGate(() => ({ up: true, paused, off: true, state: 'off', lead: null, readiness: null, row: rowOf })); // off: Calibrate needs off or stopped
function card() {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m), onRefuse: () => {}, gate });
  const btn = (label) => v.root.querySelectorAll('button').find((b) => b.textContent === label);
  return { v, sent, measure: btn('Measure'), calib: btn('Calibrate'), tau: btn('Measure τ') };
}
const locked = (b) => b.getAttribute('aria-disabled') === 'true';

test('the gate holds Measure, Calibrate and Measure τ through a reply that says no measurement runs', () => {
  paused = true;
  const { v, measure, calib, tau } = card();
  v.update(IDLE);
  for (const b of [measure, calib, tau]) assert.equal(locked(b), true, `${b.textContent} is locked by the gate`);
  assert.equal(measure.getAttribute('title'), WHY.paused, 'the title is the gate\'s reason');
  v.update(IDLE);
  assert.equal(locked(measure), true, 'a second idle reply does not unlock Measure');
  paused = false;
});

test('a busy reply locks Measure and Calibrate with the busy reason, and the next idle reply unlocks them (gate open)', () => {
  paused = false;
  const { v, measure, calib } = card();
  v.update(IDLE);
  assert.equal(locked(measure), false, 'gate open, no measurement: Measure is clickable');
  v.update(BUSY);
  assert.equal(measure.getAttribute('title'), BUSY_WHY);
  assert.equal(calib.getAttribute('title'), BUSY_WHY);
  v.update(IDLE);
  assert.equal(locked(measure), false, 'the busy lock ends with the measurement');
  assert.equal(locked(calib), false);
});

test('the gate\'s reason wins over the busy one, and a busy reply never removes the gate\'s lock', () => {
  paused = true;
  const { v, measure, calib } = card();
  v.update(BUSY);
  assert.equal(measure.getAttribute('title'), WHY.paused, 'the gate\'s reason is shown while both hold');
  v.update(IDLE);
  assert.equal(locked(measure), true, 'an idle reply after a busy one keeps the gate lock');
  assert.equal(locked(calib), true);
  paused = false;
});

test('when the gate moves while the host is busy, the busy reason shows once the gate lets go', () => {
  paused = true;
  const { v, measure } = card();
  v.update(BUSY);
  assert.equal(measure.getAttribute('title'), WHY.paused);
  paused = false;
  gate.changed(); // the page's lock pass (web/control/page.js: lock): bindLock repaints each gated control
  assert.equal(measure.getAttribute('title'), BUSY_WHY, 'the busy reason is what is left');
  v.update(IDLE);
  assert.equal(locked(measure), false);
});

test('a Follow press after a frame change asks for the opposite of the frame it shows', () => {
  paused = false;
  const { v, sent } = card();
  const press = () => { const t = v.root.querySelector('.cal-follow'); (t.querySelector('button') ?? t).click(); return sent.at(-1).on; };
  v.update(FOLLOW_ON); // the host: follow on
  v.update(IDLE); // a frame change: the host turned it off (the card shows off)
  assert.equal(press(), true, 'shown off: the press asks on');
  v.update(FOLLOW_ON); // the reply to that press: on
  assert.equal(press(), false, 'shown on: the press asks off');
});
