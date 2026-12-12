// The Fan card (web/control/panels/fan.js): its verbs' messages, and that what it shows is the board's answer (a `fan` message), never what was pressed:
// the switch is as the board last said until an answer comes, the slider follows the board, a refusal says so and forgets the state, and the card waits
// for the gate like any control (paused: locked; the crank rig has the rows too: the fan is the G474's board, not the platform's).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const { fanPanel, words } = await import('../web/control/panels/fan.js');
const { createGate } = await import('../web/control/gate/gate.js');
const { setVerbs, rowOf } = await import('../web/control/verbmsg.js');
const { cmd } = await import('../web/control/proto/cmd.js');
const { inflight } = await import('../web/control/proto/inflight.js');

const ROWS = JSON.parse(readFileSync(new URL('./verb_rows_platform.json', import.meta.url), 'utf8'));
const board = (pm, applied = pm / 1000, kick = false, level = null) => ({ pm, duty: pm / 1000, applied, kick, level });
const answer = (action, data) => ({ type: 'fan', action, ok: true, data });

function build(facts = {}) {
  setVerbs(ROWS);
  cmd.setRefusalSink(() => {});
  inflight.clear();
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
  assert.match(t.text(), /starting · pin 16\.0 % for a second, then level 0\.50 · duty 14\.5 %/);
  t.press('Fan');
  assert.deepEqual(t.sent.splice(0).map((m) => m.level), [0]);
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'true', 'still on until the board says off');
  t.panel.reply(answer('set', board(0)));
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false');
  assert.match(t.text(), /off/);
});

const release = (t, v) => { t.range.value = v; t.range.dispatchEvent(new Event('input')); t.range.dispatchEvent(new Event('change')); };

test('the level is sent on release only while the fan is on, and the slider follows what the board reports', () => {
  const t = build();
  release(t, '0.8');
  assert.equal(t.sent.length, 0, 'a level set while the fan is off waits for the switch');
  t.panel.reply(answer('get', board(145, 0.145, false, 0.5)));
  assert.equal(Number(t.range.value), 0.5, 'the slider shows the board\'s level');
  release(t, '0.8');
  assert.deepEqual(t.sent.splice(0).map(({ type, action, level }) => ({ type, action, level })), [{ type: 'fan', action: 'set', level: 0.8 }]);
});

test('Read asks fan.get; a hello asks it once, and not while the gate says the fan waits', () => {
  const t = build();
  t.press('Read');
  assert.deepEqual(t.sent.splice(0).map(({ type, action }) => ({ type, action })), [{ type: 'fan', action: 'get' }]);
  t.panel.reply(answer('get', board(0)));
  t.panel.hello();
  assert.deepEqual(t.sent.splice(0).map(({ type, action }) => `${type}.${action}`), ['fan.get', 'light.get']);
  t.panel.reply(answer('get', board(0)));
  const paused = build({ paused: true });
  paused.panel.hello();
  assert.equal(paused.sent.length, 0, 'a paused simulation takes no fan command (the row is not paused-ok)');
  assert.equal(paused.button('Fan').getAttribute('aria-disabled'), 'true');
  assert.equal(paused.button('Read').getAttribute('aria-disabled'), 'true');
});

test('a refusal (the G474 did not answer, an old firmware) is said on the card and the board\'s state is unknown again', () => {
  const t = build();
  t.panel.reply(answer('set', board(145, 0.145, false, 0.5)));
  t.panel.refused('fan: the G474 did not answer (no answer within 0.5 s)');
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false');
  assert.match(t.text(), /not read yet/);
  assert.match(t.text(), /did not answer/);
  t.panel.forget();
  assert.doesNotMatch(t.text(), /did not answer/);
});

test('the lamp row: its switch and brightness ask light.set, and it shows the board\'s duty', () => {
  const t = build();
  const lit = (level) => ({ type: 'light', action: 'set', ok: true, data: { level } });
  const range = t.root.querySelectorAll('input[type=range]')[1];
  t.press('Lamp');
  assert.deepEqual(t.sent.splice(0).map(({ type, action, level }) => ({ type, action, level })), [{ type: 'light', action: 'set', level: 0.5 }]);
  t.panel.reply(lit(0.5));
  assert.equal(t.button('Lamp').getAttribute('aria-pressed'), 'true');
  assert.equal(t.button('Fan').getAttribute('aria-pressed'), 'false');
  assert.match(t.text(), /duty 50\.0 %/);
  range.value = '0.2'; range.dispatchEvent(new Event('input')); range.dispatchEvent(new Event('change'));
  assert.deepEqual(t.sent.splice(0).map(({ type, level }) => ({ type, level })), [{ type: 'light', level: 0.2 }]);
});

test('the words: off, a level on the window, a duty off it, the start-up', () => {
  assert.equal(words(null), 'not read yet');
  assert.equal(words(board(0)), 'off');
  assert.equal(words(board(180, 0.18, false, 1)), 'level 1.00 · duty 18.0 %');
  assert.equal(words(board(300)), 'duty 30.0 %');
  assert.match(words(board(120, 0.16, true, 0.14)), /^starting/);
});
