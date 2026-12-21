// The monitor page (web/index.html): its view (web/monitor/view.js) lays out the host's board state (frame.board, hello.boardStates:
// host/safety/boardstate.py) under the feed's own states, and its page (web/monitor/render.js) paints it.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const { monitorView, FEED, STALE_S } = await import('../web/monitor/view.js');
const { monitorPage } = await import('../web/monitor/render.js');

// a cut of the host's table (its shape: layers top first, states in layer order)
const TABLE = {
  layers: ['connection', 'drives', 'board', 'ready'],
  states: {
    no_board: { layer: 'connection', title: 'No board', tone: 'alarm', means: 'm', next: 'n' },
    no_motor_power: { layer: 'drives', title: 'No motor power', tone: 'warn', means: 'm', next: 'turn it on' },
    fault: { layer: 'board', title: 'Fault', tone: 'alarm', means: 'm', next: 'clear' },
    off: { layer: 'ready', title: 'Off', tone: 'down', means: 'm', next: '' },
    on: { layer: 'ready', title: 'On', tone: 'fine', means: 'm', next: '' },
  },
};
// crank limits as hello.crank gives them: odd legs mirrored (web/shared/crank.js crankSense: sign -1)
const LIM = [{ min: -30, max: 60 }, { min: -60, max: 30 }];
const HELLO = { type: 'hello', boardStates: TABLE, machineInfo: { kind: 'real', build: '17d7316c0000' }, restDeg: 40, crank: [...LIM, ...LIM, ...LIM] };
const LIVE = { on: true, link: 'open', state: 'up', why: null, source: 'ws://h:8731/ws' };
const frame = (board, host = {}) => ({ type: 'frame', board, host: { q: [0, 0.1, 0, 0, 0, 0], qd: [0, 0, 0, 0, 0, Math.PI], power: { drives: ['on', 'off', 'on', 'on', 'on', 'on'] }, ...host } });

test('the feed comes first: off, connecting, hub down, then the board; stale keeps the board but says it', () => {
  assert.equal(monitorView({ feed: { ...LIVE, on: false }, hello: HELLO, frame: null, age: Infinity }).feed.state, 'off');
  assert.equal(monitorView({ feed: { ...LIVE, state: 'connecting' }, hello: null, frame: null, age: Infinity }).feed.state, 'connecting');
  const down = monitorView({ feed: { ...LIVE, state: 'down', why: 'the real hub does not answer' }, hello: null, frame: null, age: Infinity });
  assert.deepEqual([down.feed.state, down.banner.title], ['hub_down', FEED.hub_down.title]);
  assert.equal(monitorView({ feed: LIVE, hello: HELLO, frame: null, age: Infinity }).feed.state, 'connecting');
  assert.equal(monitorView({ feed: { ...LIVE, link: 'opening' }, hello: null, frame: null, age: Infinity }).feed.state, 'connecting');
  const lost = monitorView({ feed: { ...LIVE, link: 'lost', state: 'down' }, hello: null, frame: null, age: Infinity });
  assert.deepEqual([lost.feed.state, lost.banner.title], ['page_lost', FEED.page_lost.title]); // this page's link before the relay's word
  const live = monitorView({ feed: LIVE, hello: HELLO, frame: frame({ state: 'on', why: null, legs: [] }), age: 0.1 });
  assert.deepEqual([live.feed, live.banner.title, live.banner.tone], [null, 'On', 'fine']);
  const stale = monitorView({ feed: LIVE, hello: HELLO, frame: frame({ state: 'on', why: null, legs: [] }), age: STALE_S + 1 });
  assert.deepEqual([stale.feed.state, stale.banner.title], ['stale', 'On']);
});

test('the layers: those above the state passed, its own here, those below not judged; the feed down judges none', () => {
  const v = monitorView({ feed: LIVE, hello: HELLO, frame: frame({ state: 'no_motor_power', why: 'no valid encoder read', legs: [0, 1, 2, 3, 4, 5] }), age: 0 });
  assert.deepEqual(v.layers.map((l) => l.mark), ['ok', 'here', 'unjudged', 'unjudged']);
  assert.deepEqual(v.layers[1].states.filter((s) => s.here).map((s) => s.key), ['no_motor_power']);
  assert.deepEqual([v.banner.why, v.banner.next, v.banner.legs], ['no valid encoder read', 'turn it on', [0, 1, 2, 3, 4, 5]]);
  const off = monitorView({ feed: { ...LIVE, on: false }, hello: HELLO, frame: frame({ state: 'on', legs: [] }), age: 0 });
  assert.ok(off.layers.every((l) => l.mark === 'unjudged'));
  // the feed off or down, the hello is dropped; the states' vocabulary (words) is kept: the ladder still lists every layer
  const kept = monitorView({ feed: { ...LIVE, on: false }, hello: null, frame: null, age: Infinity, words: TABLE });
  assert.deepEqual([kept.layers.length, kept.layers.every((l) => l.mark === 'unjudged')], [TABLE.layers.length, true]);
});

test('a state the page has no words for is shown by its key, as an alarm', () => {
  const v = monitorView({ feed: LIVE, hello: HELLO, frame: frame({ state: 'new_state', why: 'x', legs: [] }), age: 0 });
  assert.deepEqual([v.banner.title, v.banner.tone], ['new_state', 'alarm']);
});

test('the legs: the drive, the crank in the pages\' θ and its rate, the named legs marked', () => {
  const v = monitorView({ feed: LIVE, hello: HELLO, frame: frame({ state: 'fault', why: 'trip', legs: [1] }), age: 0 });
  assert.equal(v.legs[1].drive, 'off');
  // θ = restDeg − sign·q: leg 1 mirrored (sign −1), so +0.1 rad reads above rest; leg 5 mirrored too: its rate +π rad/s is +180 °/s
  assert.ok(Math.abs(v.legs[1].crankDeg - (40 + 0.1 * 180 / Math.PI)) < 1e-9);
  assert.ok(Math.abs(v.legs[0].crankDeg - 40) < 1e-9);
  assert.ok(Math.abs(v.legs[5].speedDps - 180) < 1e-9);
  assert.deepEqual(v.legs.map((l) => l.named), [false, true, false, false, false, false]);
  assert.ok(monitorView({ feed: LIVE, hello: null, frame: null, age: Infinity }).legs.every((l) => l.drive === null && l.crankDeg === null));
});

test('until hello comes, the legs\' crank is unknown (null): no guessed sense or rest turns q into an angle', () => {
  const v = monitorView({ feed: LIVE, hello: null, frame: frame({ state: 'on', legs: [] }), age: 0 });
  assert.ok(v.legs.every((l) => l.crankDeg === null && l.speedDps === null));
  const noCrank = monitorView({ feed: LIVE, hello: { ...HELLO, crank: undefined }, frame: frame({ state: 'on', legs: [] }), age: 0 });
  assert.ok(noCrank.legs.every((l) => l.crankDeg === null && l.speedDps === null));
  const noRest = monitorView({ feed: LIVE, hello: { ...HELLO, restDeg: undefined }, frame: frame({ state: 'on', legs: [] }), age: 0 });
  assert.ok(noRest.legs.every((l) => l.crankDeg === null), 'a hello with crank limits but no restDeg draws no angle from a guessed rest 0');
});

test('the page paints the state, the ladder, the legs and the definitions, and takes no input of its own', () => {
  const root = document.createElement('div');
  const page = monitorPage(root);
  page.paint(monitorView({ feed: LIVE, hello: HELLO, frame: frame({ state: 'fault', why: 'trip', legs: [1] }), age: 0 }), TABLE);
  const banner = root.querySelector('.banner');
  assert.deepEqual([banner.dataset.tone, root.querySelector('.state-title').textContent], ['alarm', 'Fault']);
  assert.deepEqual([...root.querySelectorAll('.ladder li')].map((li) => li.dataset.mark), ['ok', 'ok', 'here', 'unjudged']);
  assert.equal(root.querySelectorAll('tr[data-named="yes"]').length, 1);
  assert.equal(root.querySelectorAll('.dgroup').length, TABLE.layers.length);
  assert.equal(root.querySelectorAll('button, input, select, textarea').length, 0);
  page.paint(monitorView({ feed: { ...LIVE, on: false }, hello: HELLO, frame: null, age: Infinity }), TABLE);
  assert.equal(root.querySelector('.state-title').textContent, FEED.off.title);
  // the definitions stay open across a reconnect's equal hello (drawn by content, not by object)
  root.querySelector('.defs details').open = true;
  page.paint(monitorView({ feed: LIVE, hello: HELLO, frame: null, age: Infinity }), structuredClone(TABLE));
  assert.equal(root.querySelector('.defs details').open, true);
});
