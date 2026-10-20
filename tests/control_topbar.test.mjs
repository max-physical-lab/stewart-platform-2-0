// The top bar (web/control/bar.js) on a fake DOM: a locked pill's title is the reason and its own title back when
// unlocked (its disabled state too); E-stop is in the bar, never locked, and sends its onStop; a refusal's words
// show in the row under the bar; the help popover is grouped (a heading and a list per group).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
// the fake nodes lack the few DOM calls the bar makes on placement and hit tests
const proto = document.createElement('div').constructor.prototype;
proto.insertBefore = function insertBefore(n, ref) { const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, n); return n; };
proto.contains = function contains(n) { return n === this || [...this.all()].includes(n); };
proto.getBoundingClientRect = () => ({ left: 0, right: 0, top: 0, bottom: 0 });
const appended = [];
const noop = () => {};
const mq = () => ({ matches: false, addEventListener: noop });
Object.assign(globalThis, { window: { matchMedia: mq, addEventListener: noop, innerWidth: 1280 } });
document.body = { append: (...n) => appended.push(...n) };
document.documentElement = { dataset: {}, style: { setProperty: noop } };
document.addEventListener = noop;
const { makeBar } = await import('../web/control/bar.js');

const MODES = [['balance', 'Balance', 'the host keeps a ball on the plate', 'Auto'],
  ['move', 'Move', 'set a target, then Go', 'Manual']];
const feed = { span: () => 1, setSpan: noop, onSpan: noop };
const bar = (onStop = noop) => makeBar({ modes: MODES, onMode: noop, onGhost: noop, onRate: noop, onStop, feed,
  onReset: noop, show: [], pause: document.createElement('button') });
const every = (root) => [root, ...root.all()];
const find = (root, pred) => every(root).find(pred);
const button = (label) => find(appended[0], (n) => n.tagName === 'BUTTON' && n.textContent === label);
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

test('E-stop is in the bar, never locked, and sends its stop', () => {
  appended.length = 0;
  let stops = 0;
  const b = bar(() => { stops += 1; });
  const stop = button('E-stop');
  assert.ok(stop, 'E-stop is a button of the bar');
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
  assert.ok(end, 'End loads is a button of the bar');
  assert.ok(cls(end, 'danger') && cls(end, 'opt'), 'the safety tier, like E-stop');
  // data-off while no load acts (topbar.css: hidden by visibility on a desktop, its room kept; gone on a phone)
  b.loads(false);
  assert.equal(end.getAttribute('data-off'), '', 'no load acts: off');
  b.loads(true);
  assert.equal(end.attrs['data-off'], undefined, 'a load acts: shown');
  end.dispatch('click');
  assert.equal(ends, 1);
});

test('a refusal says its words in the chip row under the bar, not in a section', () => {
  appended.length = 0;
  const b = bar();
  const chip = appended.find((n) => cls(n, 'chip-row'));
  assert.ok(chip, 'the chip row is a body-level node');
  assert.equal(chip.hidden, true);
  b.say('the host refused: out of reach');
  assert.equal(chip.textContent, 'the host refused: out of reach');
  assert.equal(chip.hidden, false);
  assert.equal(every(appended[0]).some((n) => cls(n, 'chip-row')), false, 'the bar holds no chip: the row is outside it');
});

test('the help popover: a heading and a list per group, the page words kept', () => {
  appended.length = 0;
  bar();
  const help = appended.find((n) => cls(n, 'help'));
  const heads = every(help).filter((n) => n.tagName === 'H3').map((h) => h.textContent);
  assert.deepEqual(heads, ['SIM', 'Mouse', 'Keys', 'Disturb']);
  assert.equal(every(help).filter((n) => n.tagName === 'UL').length, 4);
  const disturb = every(help).filter((n) => n.tagName === 'LI').map((li) => li.textContent);
  assert.ok(disturb.includes('Hit taps the plate') && disturb.includes('Wind gusts the ball'));
});
