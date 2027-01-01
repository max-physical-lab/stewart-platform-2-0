// The page's words for the host's board states (web/control/gate/boardstate.js) against the host's own list (tests/board_states.json, written
// by tests/test_boardstate.py from host/safety/boardstate.py STATES) and the one table that shows host, CLI and page side by side
// (docs/architecture.md, 機器狀態). What the page shows of a frame is the host's state, never one it works out by itself.
import { ON, P, byLabel, card, liveFrame } from './control_power_card.mjs';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const { BOARD, withLegs } = await import('../web/control/gate/boardstate.js');
const { makeView } = await import('hwc/control/power/view.js');
const { NO_MACHINE, rowOf } = await import('../web/control/gate/boardstate.js');
const { machineView } = makeView(rowOf, NO_MACHINE); // this machine's board words (gate/boardstate.js)
const { trouble } = await import('../web/control/power/recovery.js');
const { status } = await import('../web/control/status.js');

const HOST = JSON.parse(readFileSync(new URL('./board_states.json', import.meta.url), 'utf8')); // {state: layer}
const DOC = readFileSync(new URL('../docs/architecture.md', import.meta.url), 'utf8');
const OUT = { calibrate: 'Calibrate', dismiss: '×' };
const COLD = ['off', 'off', 'off', 'off', 'off', 'off'];
const at = (state, { power = P('off'), legs = [], host = {} } = {}) => ({ ...liveFrame({ ...power, motor: power.motor ?? 'on' }, ON, { recalibrate: { running: false, step: null, result: null }, ...host }), board: { state, why: null, legs } });

test('the page has a row for every state of the host, in its order, and no other', () => {
  assert.deepEqual(Object.keys(BOARD), Object.keys(HOST));
});

test('a state says something: a word of its own, or the alarm that stands beside the motors\' word', () => {
  for (const [state, row] of Object.entries(BOARD)) {
    assert.ok(row.word || row.alarm, state);
    assert.equal(row.word === null, ['drives', 'position'].includes(HOST[state]), `${state}: the ${HOST[state]} layer`);
  }
});

test('the documented table is the page\'s and the host\'s: state, word, alarm, way out', () => {
  const part = DOC.slice(DOC.indexOf('<!-- board-states -->'), DOC.indexOf('<!-- /board-states -->'));
  const rows = part.split('\n').filter((l) => l.startsWith('| `')).map((l) => l.split('|').slice(1, -1).map((c) => c.trim()));
  const said = rows.map(([state, , , word, alarm, out]) => [state.replaceAll('`', ''), word, alarm, out.split('（')[0]]);
  const want = Object.entries(BOARD).map(([state, r]) => [state, r.word ?? '馬達的字', r.alarm?.replace('{n}', 'N') ?? '—', OUT[r.out] ?? '—']);
  assert.deepEqual(said, want);
});

test('with no machine to speak of the word is the connection\'s, whatever the power last said', () => {
  for (const state of Object.keys(HOST).filter((s) => ['host', 'connection'].includes(HOST[s])))
    for (const power of ['off', 'on', 'stopped'])
      assert.equal(status(at(state, { power: P(power) }), { mode: 'move' }).text, BOARD[state].word, `${state}, power ${power}`);
});

test('a doubt about the position leaves the motors\' word alone and is said beside it', () => {
  for (const state of Object.keys(HOST).filter((s) => HOST[s] === 'position')) {
    const f = at(state, { power: P('stopped'), legs: [2, 4] });
    assert.equal(machineView(f).text, 'stopped, motors on', state);
    assert.equal(trouble(f).text, withLegs(BOARD[state].alarm, [2, 4]), state);
  }
});

test('a guard\'s stop is a safety stop, not a press of Stop', () => {
  assert.equal(machineView(at('tripped', { power: P('stopped') })).text, 'safety stop, motors on');
  assert.equal(machineView(at('stopped', { power: P('stopped') })).text, 'stopped, motors on');
  assert.equal(trouble(at('stopped', { power: P('stopped') })), null);
});

test('legs are named: one, several, or none known', () => {
  assert.equal(withLegs('Leg {n} not responding', [3]), 'Leg 3 not responding');
  assert.equal(withLegs('Leg {n} not responding', [1, 3]), 'Legs 1, 3 not responding');
  assert.equal(withLegs('Leg {n} not responding', []), 'A leg not responding');
  assert.equal(withLegs('Position unknown', [3]), 'Position unknown');
});

test('motors switched off are no alarm; switched on and silent they are, once', () => {
  const quiet = { ...P('off'), drives: COLD };
  assert.equal(trouble(at('no_motor_power', { power: { ...quiet, motor: 'off' } })), null);
  const { c } = card();
  c.frame({ ...at('no_motor_power', { power: { ...quiet, motor: 'on' } }), power_can: { ...ON, enable: 'no_motor_power' } });
  assert.equal(c.root.textContent.split('Motors not responding').length, 2, 'said by one line');
});

test('motors still starting are not motors that do not answer', () => {
  const { c } = card();
  c.frame({ ...at('booting', { power: { ...P('booting'), drives: COLD } }), power_can: { ...ON, enable: 'no_motor_power' } });
  assert.ok(!c.root.textContent.includes('Motors not responding'));
});

test('where no camera sees the machine Restart is the way out of a doubted position, and it is sim reset', () => {
  const { c, sent } = card();
  const f = at('turn_doubt', { power: P('stopped'), host: { recalibrate: null } });
  c.frame(f);
  assert.equal(byLabel(c.root, 'Calibrate').hidden, true);
  assert.equal(byLabel(c.root, 'Restart').hidden, false);
  byLabel(c.root, 'Restart').dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'sim', action: 'reset' }]);
  c.frame({ ...f, board: { state: 'stopped', why: null, legs: [] } });
  assert.equal(byLabel(c.root, 'Restart').hidden, true);
  c.frame(at('turn_doubt', { power: P('stopped') }));
  assert.equal(byLabel(c.root, 'Restart').hidden, true, 'a camera sees this one: Calibrate');
});
