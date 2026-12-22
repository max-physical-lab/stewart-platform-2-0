// ModeController (web/control/state/modeController.js): the table of state × event → the windows' calls, in order. Each row is one
// transition rule of the STATE DIAGRAM in the file's header; a mutation of a rule turns its row red.
import assert from 'node:assert/strict';
import test from 'node:test';
import { createPageState } from '../web/control/state/pageState.js';
import { createModeController, isSlider } from '../web/control/state/modeController.js';

// a controller in mode `start`, with recording windows; leads: what fx.leads() answers
function rig(start, { leads = false } = {}) {
  const store = createPageState({ mode: start });
  const calls = [];
  const rec = (name) => (...a) => { calls.push(a.length ? `${name}(${a.map(String).join(',')})` : name); return undefined; };
  const fx = {
    pick: rec('pick'), collision: rec('collision'), moveShow: rec('moveShow'), catcherShow: rec('catcherShow'), machineReset: rec('machineReset'),
    moveCancel: rec('moveCancel'), scriptCancel: rec('scriptCancel'), inspectClear: rec('inspectClear'), sendMode: rec('sendMode'),
    hint: rec('hint'), redraw: rec('redraw'), streaming: rec('streaming'), adoptEnter: rec('adoptEnter'), idle: rec('idle'), adoptDrop: rec('adoptDrop'),
    leads: () => leads, retell: rec('retell'), knows: (m) => m !== 'zz', // zz: a mode the host does not have
  };
  return { store, calls, c: createModeController({ store, fx }) };
}

// the calls a set of `to` from `from` makes (send: whether the host is told)
const SET_TO_STREAM = ['pick(stream)', 'collision(true)', 'moveShow(false)', 'catcherShow(false)', 'machineReset', 'moveCancel', 'scriptCancel',
  'sendMode(stream)', 'hint(stream)', 'redraw', 'streaming(true)', 'adoptEnter(stream)'];
const SET_TO_MOVE = ['pick(move)', 'collision(true)', 'moveShow(true)', 'catcherShow(false)', 'machineReset', 'moveCancel', 'scriptCancel',
  'sendMode(move)', 'hint(move)', 'redraw', 'streaming(false)', 'adoptEnter(move)'];
const SET_TO_BALANCE = ['pick(balance)', 'collision(false)', 'moveShow(false)', 'catcherShow(true)', 'machineReset', 'moveCancel', 'scriptCancel',
  'inspectClear', 'sendMode(balance)', 'idle', 'streaming(false)', 'adoptDrop'];
const HELLO_TO_IDLE = ['pick(idle)', 'collision(false)', 'moveShow(false)', 'catcherShow(false)', 'machineReset', 'moveCancel', 'scriptCancel',
  'inspectClear', 'idle', 'streaming(false)', 'adoptDrop']; // send false: no sendMode

// [name, start mode, event (a function of the controller), expected calls, expected mode after]
const TABLE = [
  ['idle → stream (the page chose it: told the host)', 'idle', (c) => c.set('stream'), SET_TO_STREAM, 'stream'],
  ['stream → move (a slider mode to a slider mode: the Move draft shows)', 'stream', (c) => c.set('move'), SET_TO_MOVE, 'move'],
  ['move → balance (a non-slider: the target goes idle, the catcher shows)', 'move', (c) => c.set('balance'), SET_TO_BALANCE, 'balance'],
  ['balance → balance (the same mode: nothing)', 'balance', (c) => c.set('balance'), [], 'balance'],
  ['null → idle, from a hello (the host\'s mode, sent to nobody)', null, (c) => c.hello('idle'), HELLO_TO_IDLE, 'idle'],
  ['a hello with the mode shown: set again (cleared first), sent to nobody', 'move', (c) => c.hello('move'),
    SET_TO_MOVE.filter((x) => x !== 'sendMode(move)'), 'move'],
  ['stream → move from a frame (follow: shown, not sent)', 'stream', (c) => c.follow('move'),
    SET_TO_MOVE.filter((x) => x !== 'sendMode(move)'), 'move'],
  ['a frame names a mode the page does not know: nothing', 'idle', (c) => c.follow('zz'), [], 'idle'],
  ['a frame names the mode shown: nothing', 'move', (c) => c.follow('move'), [], 'move'],
  ['an unknown mode chosen: no row, nothing shown or sent, the mode kept (set returns false)', 'idle', (c) => c.set('zz'), [], 'idle'],
  ['host rebuilt, stream, leads: the target is told again', 'stream', (c) => c.rebuilt(), ['retell'], 'stream'],
  ['host rebuilt, stream, does not lead: the host\'s target is adopted', 'stream', (c) => c.rebuilt(), ['adoptEnter(stream)'], 'stream'],
  ['host rebuilt, move: nothing (only Stream tells or adopts)', 'move', (c) => c.rebuilt(), [], 'move'],
];

for (const [name, start, event, want, after] of TABLE) {
  test(`mode: ${name}`, () => {
    const leads = name.startsWith('host rebuilt, stream, leads');
    const { store, calls, c } = rig(start, { leads });
    event(c);
    assert.deepEqual(calls, want);
    assert.equal(store.get().mode, after, 'the store holds the mode the page shows');
  });
}

test('mode: the slider modes are stream and move, nothing else (the target is the sliders\')', () => {
  assert.deepEqual(['stream', 'move', 'idle', 'balance', null].map(isSlider), [true, true, false, false, false]);
});
