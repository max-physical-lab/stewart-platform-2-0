// The console (web/control/console.js) on a fake DOM: a locked pill's title is the reason and its own title back when
// unlocked (its disabled state too); E-stop is in it, never locked, and sends its onStop; End loads keeps its room; a
// refusal's words show in its status line; a sim has TIME and WORLD and no LINK, a real machine the other way round;
// View ▾'s help is grouped (a heading and a list per group).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
// the fake nodes lack the few DOM calls the console makes on placement and hit tests
const proto = document.createElement('div').constructor.prototype;
proto.contains = function contains(n) { return n === this || [...this.all()].includes(n); };
proto.getBoundingClientRect = () => ({ left: 0, right: 0, top: 0, bottom: 0 });
const appended = [];
const noop = () => {};
const mq = () => ({ matches: false, addEventListener: noop });
Object.assign(globalThis, { window: { matchMedia: mq, addEventListener: noop, innerWidth: 1280 },
  localStorage: { getItem: () => null, setItem: noop, removeItem: noop } });
document.body = { append: (...n) => appended.push(...n) };
document.documentElement = { dataset: {}, style: { setProperty: noop } };
document.addEventListener = noop;
const { makeConsole: makeBar } = await import('../web/control/console.js');
const { machinePill } = await import('../web/control/machinepill.js');

const MODES = [['balance', 'Balance', 'the host keeps a ball on the plate', 'Auto'],
  ['move', 'Move', 'set a target, then Go', 'Manual']];
const feed = { span: () => 1, setSpan: noop, onSpan: noop };
const bar = (onStop = noop) => makeBar({ modes: MODES, onMode: noop, onGhost: noop, onRate: noop, onStop, feed,
  onReset: noop, show: [], pause: document.createElement('button') });
const every = (root) => [root, ...root.all()];
const find = (root, pred) => every(root).find(pred);
const button = (label) => find(appended.find((n) => cls(n, 'console')), (n) => n.tagName === 'BUTTON' && n.textContent === label);
const pill = button;
const cls = (n, c) => n.className.split(' ').includes(c);
// a title: the property (a lock sets it) or the attribute (the builders set it)
const titleOf = (n) => n.title || n.getAttribute('title');

test('a locked pill says why; unlocked, its own title (group: mode) back; disabled while locked', () => {
  appended.length = 0;
  const b = bar();
  assert.equal(titleOf(pill('Balance')), 'auto: the host keeps a ball on the plate');
  b.lock('Power is off');
  assert.equal(pill('Balance').title, 'Power is off');
  assert.equal(pill('Move').title, 'Power is off');
  assert.equal(pill('Balance').disabled, true);
  b.lock(null);
  assert.equal(titleOf(pill('Move')), 'manual: set a target, then Go');
  assert.equal(pill('Move').disabled, false);
});

test('a retitle while locked keeps the reason; unlocked, it is the mode title', () => {
  appended.length = 0;
  const b = bar();
  b.lock('Paused: Resume first');
  b.retitle('move', 'manual: sliders streamed live (50 Hz)');
  assert.equal(pill('Move').title, 'Paused: Resume first');
  b.lock(null);
  assert.equal(pill('Move').title, 'manual: sliders streamed live (50 Hz)');
});

test('E-stop is in the console, never locked, and sends its stop', () => {
  appended.length = 0;
  let stops = 0;
  const b = bar(() => { stops += 1; });
  const stop = button('E-stop');
  assert.ok(stop, 'E-stop is a button of the console');
  assert.equal(titleOf(stop), 'brake and hold: every drive brakes to rest (F7) and holds');
  assert.ok(cls(stop, 'opt') && cls(stop, 'danger'));
  b.lock('Not connected to the host');
  assert.equal(stop.disabled, undefined, 'lock() never disables it');
  stop.dispatch('click');
  assert.equal(stops, 1);
});

test('End loads is beside E-stop, sends its stop, and its room stays while no load acts', () => {
  appended.length = 0;
  let ends = 0;
  const b = makeBar({ modes: MODES, onMode: noop, onGhost: noop, onRate: noop, onStop: noop, onEndLoads: () => { ends += 1; },
    feed, onReset: noop, show: [], pause: document.createElement('button') });
  const end = button('End loads');
  assert.ok(end, 'End loads is a button of the console');
  assert.ok(cls(end, 'danger') && cls(end, 'opt'), 'the safety tier, like E-stop');
  // data-off while no load acts (console.css: dimmed, its room kept)
  b.loads(false);
  assert.equal(end.getAttribute('data-off'), '', 'no load acts: off');
  b.loads(true);
  assert.equal(end.attrs['data-off'], undefined, 'a load acts: shown');
  end.dispatch('click');
  assert.equal(ends, 1);
});

test('a refusal says its words in the status line, a lock first, ready when neither', () => {
  appended.length = 0;
  const b = bar();
  const status = find(appended[0], (n) => cls(n, 'status'));
  assert.equal(status.textContent, 'ready');
  b.say('the host refused: out of reach');
  assert.equal(status.textContent, 'the host refused: out of reach');
  b.lock('Power is off');
  assert.equal(status.textContent, 'Power is off', 'the lock is said over a refusal');
});

test('a sim has TIME and WORLD and no LINK; a real machine has LINK and neither', () => {
  appended.length = 0;
  const machine = machinePill();
  const b = makeBar({ modes: MODES, onMode: noop, onGhost: noop, onRate: noop, onStop: noop, feed, onReset: noop, show: [],
    pause: document.createElement('button'), machine });
  const rowOf = (c) => find(appended.find((n) => cls(n, 'console')), (n) => cls(n, 'row') && cls(n, c));
  b.configure({ kMax: 4, disturb: {} }, 'sim');
  assert.deepEqual(['time', 'world', 'link'].map((c) => rowOf(c).hidden), [false, false, true]);
  b.configure(null, 'real');
  assert.deepEqual(['time', 'world', 'link'].map((c) => rowOf(c).hidden), [true, true, false]);
  assert.equal(button('End loads').hidden, true, 'nothing to end on a real machine');
});

test('the help in View ▾: a heading and a list per group, the page words kept', () => {
  appended.length = 0;
  bar();
  const help = find(appended.find((n) => cls(n, 'viewpop')), (n) => cls(n, 'help'));
  const heads = every(help).filter((n) => n.tagName === 'H3').map((h) => h.textContent);
  assert.deepEqual(heads, ['Time', 'Mouse', 'Keys', 'Disturb']);
  assert.equal(every(help).filter((n) => n.tagName === 'UL').length, 4);
  const disturb = every(help).filter((n) => n.tagName === 'LI').map((li) => li.textContent);
  assert.ok(disturb.includes('Hit taps the plate') && disturb.includes('Wind gusts the ball'));
});
