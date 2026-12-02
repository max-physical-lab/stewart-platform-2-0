// The page's gate (web/control/status.js: gateFrom, whyNot), the refusals' one table (refusals.js: route, makeRefusals),
// and the controls the gate locks on a fake DOM (power.js, move.js): one reason per control, Escape drops a pending Go,
// a refused pause or rate says so in the top bar and never lands on the Pitcher card, the out-of-reach format.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
const { LEASED, PAUSED_DRAFT, WHY, gateFrom, has, outOfReach, status, targetHint, whyNot } = await import('../web/control/status.js');
const { noteOf } = await import('../web/control/target.js');
const { pauseControl } = await import('../web/control/pause.js');
const { makeRefusals, route } = await import('../web/control/refusals.js');
const { powerCard } = await import('../web/control/power.js');
const { movePanel } = await import('../web/control/move.js');

const up = { up: true, paused: false, off: false, lead: null };
const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const POWER = (state, o = {}) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null, clearable: false, ...o });
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
// a lock is aria-disabled (the kit's button stays focusable); the reason sits outside the button, so textContent is the label
const locked = (b) => b.getAttribute('aria-disabled') === 'true';

test('the gate: ok when linked, running, powered and nobody else drives; one reason each, the link first', () => {
  assert.equal(gateFrom(up).ok, true);
  assert.equal(whyNot(gateFrom(up)), null);
  const paused = gateFrom({ ...up, paused: true });
  assert.equal(paused.ok, false);
  assert.equal(whyNot(paused), WHY.paused);
  assert.equal(whyNot(paused, { paused: false }), null, 'Release: taken while paused');
  const off = gateFrom({ ...up, off: true });
  assert.equal(whyNot(off), WHY.off);
  assert.equal(whyNot(off, { off: false }), null, 'the Pitcher: its world runs without the drives');
  const led = gateFrom({ ...up, lead: '#7 agent' });
  assert.equal(led.ok, false);
  assert.equal(whyNot(led), LEASED('#7 agent'));
  assert.equal(whyNot(led), 'Another page drives (#7 agent): Take control');
  assert.equal(whyNot(led, { free: true }), null, 'a free verb (E-stop, a script\'s Stop) is every page\'s');
  const down = gateFrom({ ...up, up: false, paused: true });
  assert.equal(down.ok, false);
  assert.equal(whyNot(down), WHY.down, 'no link is the first reason');
});

test('has: whether this hub takes a verb (hello.verbs), not a kind flag', () => {
  const hello = { verbs: [{ type: 'sim', action: 'drop' }, { type: 'move', action: null }] };
  assert.ok(has(hello, 'sim', 'drop') && has(hello, 'move'));
  assert.equal(has(hello, 'sim', 'throw'), null);
  assert.equal(has({}, 'move'), null);
});

test('refusals: one route per type, and per sim action; a pause or a rate never lands on the Pitcher', () => {
  assert.equal(route('stream'), 'target');
  assert.equal(route('mode'), 'mode');
  assert.equal(route('sim', 'pause'), 'pause');
  assert.equal(route('sim', 'timescale'), 'rate');
  assert.equal(route('sim', 'throw'), 'pitch');
  assert.equal(route('sim', 'preview'), 'pitch');
  for (const a of ['disturb', 'undisturb', 'stream']) assert.equal(route('sim', a), 'disturb');
  assert.equal(route('stopScript'), 'script');
  assert.equal(route('nowhere'), null);
  // a verb row's widget prefix routes first (the host answers the widget with the refusal); the type's table is the fallback
  assert.equal(route('power', 'reboot', 'power.reboot'), 'power');
  assert.equal(route('claim', undefined, 'lease.chip'), 'lease');
  assert.equal(route('script', 'pause', 'script.run'), 'script');
  assert.equal(route('nowhere', undefined, 'move.go'), 'move');
  assert.equal(route('mode', undefined, 'bar.modes'), 'mode');
});

test('a refused pause or rate says so in the top bar; the Pitcher hears only its own actions', () => {
  const got = [];
  const rec = (name) => (...a) => got.push([name, ...a]);
  const r = makeRefusals({ now: { alert: rec('now') }, pose: { failed: rec('pose') }, move: { failed: rec('move') },
    script: { failed: rec('script') }, catcher: { failed: rec('pitch') },
    power: { failed: rec('power') }, disturbs: { failed: rec('disturb') },
    bar: { say: rec('say') }, pause: { failed: rec('pause') }, mode: () => 'move' });
  r.refused({ re: 'sim', action: 'pause', message: 'the simulation is paused: Resume first' });
  assert.deepEqual(got, [['say', 'the simulation is paused: Resume first'], ['pause']]);
  got.length = 0;
  r.refused({ re: 'sim', action: 'timescale', message: 'past what this computer runs' });
  assert.deepEqual(got, [['say', 'past what this computer runs']]); // the rate's refusal ends its wait in the store (no place of its own)
  got.length = 0;
  r.refused({ re: 'sim', action: 'throw', message: 'no ball' });
  assert.deepEqual(got, [['pitch', 'no ball', 'throw']]);
  got.length = 0;
  r.refused({ re: 'mode', message: 'the host holds Balance' });
  assert.deepEqual(got, [['say', 'the host holds Balance'], ['now', 'mode refused: the host holds Balance']]); // the page shows the host's mode again (its frame); the store ends the wait
});

test('out of reach is one format; the Target says what its sliders do now', () => {
  assert.equal(outOfReach('leg 2'), 'out of reach: leg 2');
  assert.equal(targetHint('stream', null), 'Stream: live');
  assert.equal(targetHint('move', null), 'draft: Go to send');
  assert.equal(targetHint('stream', WHY.paused), WHY.paused);
  assert.equal(targetHint('move', WHY.paused), PAUSED_DRAFT, 'a Move draft applies on Resume');
  assert.equal(targetHint('move', WHY.off), 'draft: Go to send', 'a draft is editable whatever the gate says');
  assert.equal(targetHint('stream', WHY.down), WHY.down);
});

test('a refused target says it in the one out-of-reach format, the held target after it', () => {
  assert.equal(noteOf({ refused: true, failed: [2], why: null }), 'out of reach: leg 2 · the target stays at the last reachable pose');
  assert.equal(noteOf({ refused: true, failed: [1], why: 'leg 1 out of reach' }, false), 'out of reach: leg 1 out of reach');
  assert.equal(noteOf({ ok: true }), '');
});

test('P pauses or resumes only where the Pause button is shown (a sim) and the link is up', () => {
  const keys = [], sent = [];
  document.addEventListener = (type, fn) => { if (type === 'keydown') keys.push(fn); };
  document.body = document.createElement('body');
  const press = (key) => keys.forEach((fn) => fn({ key, target: document.createElement('div'), preventDefault() {} }));
  let up = true;
  const pc = pauseControl((on) => sent.push(on), { up: () => up });
  press('p');
  assert.deepEqual(sent, [], 'no sim (hello): no button, no P');
  pc.hello({ paused: false, t: 0 });
  up = false;
  press('p');
  assert.deepEqual(sent, [], 'the link is down: nothing sent');
  up = true;
  press('P');
  assert.deepEqual(sent, [true]);
});

test('the no-ball line names the Pitcher\'s Place, not a Drop', () => {
  const f = { host: { mode: 'balance', power: { state: 'on', drives: [] } }, rt: 1, sim: { ball: null, behind: false } };
  const s = status(f, { mode: 'balance', target: [0, 0], settle: 5 });
  assert.equal(s.text, 'no ball');
  assert.match(s.say, /Place/);
  assert.doesNotMatch(s.say, /Drop/);
});

test('Enable waits with its reason while gated; Release stays (the host takes it while paused)', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => 0, later: () => 0 });
  c.frame(POWER('stopped'), { enable: null, release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' });
  c.gate(WHY.paused);
  assert.equal(locked(byLabel(c.root, 'Enable')), true);
  assert.equal(byLabel(c.root, 'Enable').title, WHY.paused);
  assert.equal(locked(byLabel(c.root, 'Release')), false);
  byLabel(c.root, 'Release').dispatch('click');
  byLabel(c.root, 'Confirm release').dispatch('click'); // two presses (power.js ARM_MS)
  assert.deepEqual(sent, [{ type: 'power', action: 'release' }]);
  c.gate(null);
  assert.equal(locked(byLabel(c.root, 'Enable')), false);
  assert.notEqual(byLabel(c.root, 'Enable').title, WHY.paused);
});

test('Go waits with its reason while gated; Escape drops a pending Go, which is then never sent', () => {
  const sent = [], checks = [];
  const p = movePanel({ running: () => true, go: (t, s) => sent.push([t, s]), getTarget: () => [0, 0, 0, 0, 0, 0],
    check: () => checks.push(1) });
  const go = p.tail[1];
  p.gate(WHY.paused);
  assert.equal(locked(go), true);
  assert.equal(go.title, WHY.paused);
  go.dispatch('click');
  assert.equal(sent.length, 0);
  assert.equal(checks.length, 0);
  p.gate(null);
  assert.equal(locked(go), false);
  go.dispatch('click'); // no verdict: the check first
  assert.equal(checks.length, 1);
  p.escape();
  p.verdict('clear');
  assert.equal(sent.length, 0, 'the Go Escape dropped is never sent');
});
