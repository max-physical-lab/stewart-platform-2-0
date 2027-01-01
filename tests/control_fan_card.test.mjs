// The Fan card (web/control/panels/fan.js): its verbs' messages, and that what it shows is the board's answer (a `fan` message), never what was pressed:
// the switch is as the board last said until an answer comes, the output follows the hand on its slider, a refusal says so and forgets the state, and the card waits
// for the gate like any control (paused: locked; the crank rig has the rows too: the fan is the G474's board, not the platform's).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
let painted = []; // what waits for the next animation frame
globalThis.requestAnimationFrame = (fn) => painted.push(fn);
const frame = () => { const was = painted; painted = []; for (const fn of was) fn(); };
const { fanPanel } = await import('../web/control/panels/fan.js');
const { createGate } = await import('hwc/control/gate/gate.js');
const { setVerbs, rowOf } = await import('../web/control/verbmsg.js');
const { cmd } = await import('../web/control/proto/cmd.js');
const { inflight } = await import('../web/control/proto/inflight.js');

const ROWS = JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'));
const board = (pm, applied = pm / 1000, kick = false, level = null) => ({ pm, duty: pm / 1000, applied, kick, level });
const answer = (action, data) => ({ type: 'fan', action, ok: true, data });

function build(facts = {}) {
  setVerbs(ROWS);
  cmd.setRefusalSink(() => {});
  inflight.clear();
  painted = [];
  const sent = [];
  const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.end ?? []), ...(o.body ?? [])); return { root, body: root, size: () => 'm', show() {} }; } };
  const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'off', lead: null, readiness: null, row: rowOf, ...facts }));
  const panel = fanPanel(desk, (m) => { sent.push(m); return true; }, gate);
  const root = panel.win.root;
  const button = (label) => [...root.querySelectorAll('button')].find((b) => b.textContent === label);
  const press = (label) => button(label).dispatchEvent(new Event('click'));
  return { panel, sent, root, button, press, gate, range: root.querySelector('input[type=range]'), text: () => root.textContent };
}

test('the rows: fan.set takes a level 0-1 (any power state, the lease), fan.get is a free read; both are on the platform rig', () => {
  build();
  const set = rowOf('fan', 'set'), get = rowOf('fan', 'get');
  assert.ok(set && get);
  assert.deepEqual([set.lease, get.lease, set.power, get.power, set.drives], ['lease', 'free', 'any', 'any', false]);
  assert.deepEqual(set.bounds.level, [0, 1]);
});

test('the switch asks for the level on, and for 0 off; it is repainted from the answer only', () => {
  const t = build();
  t.press('Fan');
  assert.deepEqual(t.sent.splice(0).map(({ type, action, level }) => ({ type, action, level })), [{ type: 'fan', action: 'set', level: 0.5 }]);
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false', 'nothing is shown on until the board says so');
  t.panel.reply(answer('set', board(145, 0.16, true, 0.5)));
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'true');
  frame();
  t.press('Fan');
  assert.deepEqual(t.sent.splice(0).map((m) => m.level), [0]);
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'true', 'still on until the board says off');
  t.panel.reply(answer('set', board(0)));
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false');
});

const drag = (r, ...vs) => { for (const v of vs) { r.value = String(v); r.dispatchEvent(new Event('input')); } };
const release = (r) => r.dispatchEvent(new Event('change'));
const lit = (level, action = 'set') => ({ type: 'light', action, ok: true, data: { level } });

test('the lamp follows the hand: the newest level each animation frame, none waiting for an answer; the one let go of is the one kept', () => {
  const t = build(), lamp = t.root.querySelectorAll('input[type=range]')[1];
  const sent = () => t.sent.splice(0).map(({ type, action, level, live }) => ({ type, action, level, live }));
  t.panel.reply(lit(0.5, 'get'));
  drag(lamp, 0.51);
  assert.deepEqual(sent(), [{ type: 'light', action: 'set', level: 0.51, live: true }], 'the first goes at once');
  drag(lamp, 0.52, 0.55, 0.6);
  assert.deepEqual(sent(), [], 'one a frame');
  frame();
  assert.deepEqual(sent(), [{ type: 'light', action: 'set', level: 0.6, live: true }], 'the newest, with no answer yet');
  t.panel.reply(lit(0.51));
  assert.equal(Number(lamp.value), 0.6, 'an answer never pulls the slider from under the hand');
  drag(lamp, 0.7);
  release(lamp);
  frame();
  assert.deepEqual(sent(), [{ type: 'light', action: 'set', level: 0.7, live: undefined }]);
  frame();
  frame();
  assert.deepEqual([sent(), painted], [[], []], 'at rest nothing runs');
});

test('the hand turns an output on from off, and off at 0; the switch then brings back a level', () => {
  const t = build();
  t.panel.reply(answer('get', board(0)));
  drag(t.range, 0.2);
  assert.deepEqual(t.sent.splice(0).map((m) => m.level), [0.2]);
  t.panel.reply(answer('set', board(125, 0.16, true, 0.2)));
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'true');
  drag(t.range, 0);
  release(t.range);
  frame();
  assert.deepEqual(t.sent.splice(0).map((m) => m.level), [0]);
  t.panel.reply(answer('set', board(0, 0, false, 0)));
  frame();
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false');
  t.press('Fan');
  assert.deepEqual(t.sent.splice(0).map((m) => m.level), [0.5]);
  assert.equal(Number(t.range.value), 0.5);
});

test('a drag that ends where it began is let go of like any other: its level is the one kept', () => {
  const t = build(), lamp = t.root.querySelectorAll('input[type=range]')[1];
  t.panel.reply(lit(0.5, 'get'));
  drag(lamp, 0.6, 0.5);
  release(lamp);
  frame();
  assert.deepEqual(t.sent.map(({ level, live }) => [level, live]), [[0.6, true], [0.5, undefined]]);
});

test('the slider starts where the board is', () => {
  const t = build();
  t.panel.reply(answer('get', board(145, 0.145, false, 0.35)));
  assert.equal(Number(t.range.value), 0.35);
});

test('each output is one line, a switch and its level in percent; a hello asks the board for both, and not while the gate says the fan waits', () => {
  const t = build();
  const lines = [...t.root.querySelectorAll('.fan-row')];
  assert.deepEqual(lines.map((l) => [...l.querySelectorAll('button')].map((b) => b.textContent)), [['Fan'], ['Lamp']]);
  assert.deepEqual(lines.map((l) => l.querySelector('output').textContent), ['50 %', '50 %']);
  assert.deepEqual(lines.map((l) => l.querySelector('input[type=range]').getAttribute('aria-label')), ['Fan level', 'Lamp brightness']);
  t.panel.hello();
  assert.deepEqual(t.sent.splice(0).map(({ type, action }) => `${type}.${action}`), ['fan.get', 'light.get']);
  t.panel.reply(answer('get', board(0)));
  const paused = build({ paused: true });
  paused.panel.hello();
  assert.equal(paused.sent.length, 0, 'a paused simulation takes no fan command (the row is not paused-ok)');
  assert.equal(paused.button('Fan').getAttribute('aria-disabled'), 'true');
});

test('a refusal (the G474 did not answer, an old firmware) is said on the card and the board\'s state is unknown again', () => {
  const t = build();
  t.panel.reply(answer('set', board(145, 0.145, false, 0.5)));
  t.panel.refused('fan: the G474 did not answer (no answer within 0.5 s)');
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false');
  assert.match(t.text(), /did not answer/);
  t.panel.forget();
  assert.doesNotMatch(t.text(), /did not answer/);
});

test('the lamp row: its switch and brightness ask light.set, and it shows the board\'s duty', () => {
  const t = build();
  const range = t.root.querySelectorAll('input[type=range]')[1];
  t.press('Lamp');
  assert.deepEqual(t.sent.splice(0).map(({ type, action, level }) => ({ type, action, level })), [{ type: 'light', action: 'set', level: 0.5 }]);
  t.panel.reply(lit(0.5));
  assert.equal(t.button('Lamp').getAttribute('aria-pressed'), 'true');
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false');
  assert.equal(t.root.querySelectorAll('output')[1].textContent, '50 %');
  frame();
  drag(range, 0.2);
  assert.deepEqual(t.sent.splice(0).map(({ type, level }) => ({ type, level })), [{ type: 'light', level: 0.2 }]);
});
