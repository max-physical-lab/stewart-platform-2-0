// The desk's layout on happy-dom (web/control/win/desk.js), behaviourally: a window's floor is its layout's min (the narrow view's own), a squeezed
// window's body scrolls (its max height), the safety window stays above the others, and in the narrow view the instruments are tiles in
// the strip. happy-dom has no layout, so a window's box is synthetic: its height from its size, its width from its inline style (the stub
// below); ready() runs the desk's arrange pass synchronously, so each test reads the layout it made.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
// the prototype that owns getBoundingClientRect (a section inherits it from the element base, not the div's class)
let proto = Object.getPrototypeOf(document.createElement('section'));
while (!Object.hasOwn(proto, 'getBoundingClientRect')) proto = Object.getPrototypeOf(proto);
const HEIGHT = { c: 40, s: 200, m: 400, l: 600 };
const num = (v) => parseFloat(v) || 0;
// a `.win` section is as tall as its size and as wide as its inline width; any other node measures nothing
proto.getBoundingClientRect = function () {
  const isWin = this.classList?.contains('win');
  const x = num(this.style?.getPropertyValue('--win-x')), y = num(this.style?.getPropertyValue('--win-y'));
  const w = isWin ? num(this.style.getPropertyValue('--win-w')) || 300 : 0;
  const h = isWin ? (HEIGHT[this.dataset?.size] ?? 300) + num(this.dataset?.more) : 0; // more: what its content grew by
  return { left: x, top: y, right: x + w, bottom: y + h, width: w, height: h, x, y };
};
let narrowView = false;
const SAVED = []; // the keys the desk saves (a window the user moved or sized is saved; a strip tile is not)
// the strip's query only (the phone's is another max-width query: phone.js PHONE)
const mq = (q) => ({ matches: narrowView && q === `(max-width: ${STRIP_MAX - 1}px)`, addEventListener() {}, removeEventListener() {} });
const observed = new Map(); // node -> its ResizeObserver's callback
class ResizeObserverStub { constructor(fn) { this.fn = fn; } observe(n) { observed.set(n, this.fn); } unobserve() {} disconnect() {} }
Object.assign(globalThis, { ResizeObserver: ResizeObserverStub,
  window: { innerWidth: 1280, innerHeight: 800, matchMedia: mq, addEventListener() {}, removeEventListener() {} },
  localStorage: { getItem: () => null, setItem: (k) => SAVED.push(k), removeItem() {} } });
const { makeDesk } = await import('hwc/control/win/desk.js');
const { hit } = await import('hwc/control/win/layout.js');
const { STRIP_MAX } = await import('hwc/control/win/strip.js');
const { PLAN, registry } = await import('../web/control/plan.js');
const { layoutOf } = await import('../web/control/plan.js');

// the page's plan with one more window in the left column (no such window in the registry): enough to overfill it at 800 px
const CROWDED = { ...PLAN, left: PLAN.left.toSpliced(2, 0, 'spare') };
const WIDTH = { s: 260, m: 340, l: 420 };
let seq = 0;
// a desk with the registry's plan, the given windows added (their registry sizes and kinds), and laid out once
function deskWith(ids, narrow = false, sizes = {}) {
  narrowView = narrow;
  const desk = makeDesk({ plan: CROWDED, registry, key: `test.desk.${seq++}` });
  const wins = {};
  for (const id of ids) {
    const l = layoutOf(id);
    wins[id] = desk.add({ id, kind: 'card', title: id, sizes: sizes[id] ?? ['s', 'm', 'l'], widths: WIDTH, body: [] });
    if (l?.size === 's') wins[id].root.dataset.size = 's';
  }
  desk.ready();
  return { desk, wins, done: () => { desk.dispose(); narrowView = false; } };
}
const LEFT = ['power', 'target', 'spare', 'pitcher', 'disturb'];

test('the desk floor is the layout\'s min: a window with a min is never fitted below it, one without steps down to its first size', () => {
  const { wins, done } = deskWith([...LEFT, 'fan']);
  try {
    // six windows at m in a column of an 800 px view: the fit steps the shrink list down, then the columns from the bottom up
    assert.equal(wins.pitcher.size(), 's', 'pitcher (no min, shrink rank 1) steps down to its first size');
    assert.equal(wins.target.size(), 'm', 'target (min m) keeps its min');
    assert.equal(wins.power.size(), 'm', 'power (min m) keeps its min');
    assert.equal(wins.disturb.size(), 'm', 'disturb (min m) keeps its min');
    // the column is still too tall with the shrink list spent: the last listed unsaved window is minimised to its title (arrange.js fit), the others clear
    assert.equal(wins.fan.size(), 'c', 'fan (no min) is minimised once the shrink list is spent and the column is still too tall');
  } finally { done(); }
});

test('a window with one open size has nothing to pick, but once the desk folded it to its title it can be opened again', () => {
  const alone = deskWith(['fan'], false, { fan: ['m'] });
  try {
    assert.equal(alone.wins.fan.size(), 'm');
    assert.equal(alone.wins.fan.root.querySelector('.grow').hidden, true, 'open: no other size');
  } finally { alone.done(); }
  const { wins, done } = deskWith([...LEFT, 'fan'], false, { fan: ['m'] });
  try {
    assert.equal(wins.fan.size(), 'c', 'the full column folds it');
    assert.equal(wins.fan.root.querySelector('.grow').hidden, false, 'folded: it can be opened');
  } finally { done(); }
});

test('a squeezed window (disturb, squeeze 160) gets a max height and a scrolling body in a fitted column; the others do not', () => {
  // power (m) then disturb (m) in a column of 800 px: disturb gets the 378 px left, above its 160 px squeeze
  const { wins, done } = deskWith(['power', 'disturb']);
  try {
    assert.ok(wins.disturb.root.style.getPropertyValue('--win-max-h').endsWith('px'), `disturb max height: "${wins.disturb.root.style.getPropertyValue('--win-max-h')}"`);
    assert.equal(wins.disturb.body.style.getPropertyValue('--body-oy'), 'auto', 'its body scrolls');
    assert.equal(wins.power.root.style.getPropertyValue('--win-max-h'), '', 'power has no squeeze');
    assert.equal(wins.power.body.style.getPropertyValue('--body-oy'), '', 'power\'s body does not scroll');
  } finally { done(); }
});

test('the safety window (power) is above every other window: its z-index is the safety band, the others are below it', () => {
  const { wins, done } = deskWith(['power', 'target', 'pitcher']);
  try {
    assert.equal(wins.power.root.style.getPropertyValue('--win-z'), '1000');
    assert.ok(Number(wins.target.root.style.getPropertyValue('--win-z')) < 1000, `target z ${wins.target.root.style.getPropertyValue('--win-z')}`);
  } finally { done(); }
});

test('the narrow view: the instruments are tiles collapsed in the strip (below the columns), and the columns keep their windows', () => {
  const { wins, done } = deskWith(['power', 'target', 'drives', 'tracking', 'time'], true);
  try {
    for (const t of ['drives', 'tracking', 'time']) {
      assert.equal(wins[t].size(), 'c', `${t} is a tile: collapsed`);
      assert.notEqual(wins[t].root.style.getPropertyValue('--win-y'), '', `${t} is placed in the strip`);
    }
    const colBottom = Math.max(num(wins.power.root.style.getPropertyValue('--win-y')) + HEIGHT[wins.power.root.dataset.size], num(wins.target.root.style.getPropertyValue('--win-y')) + HEIGHT[wins.target.root.dataset.size]);
    assert.ok(num(wins.drives.root.style.getPropertyValue('--win-y')) >= colBottom - 1, 'the strip is under the columns');
  } finally { done(); }
});

test('the narrow view has its own floor: target (narrow min s) fits down to s where the desk keeps it at m', () => {
  // six windows: the column is still over the view once the shrink list has done what it can, so the fit reaches the columns' windows
  const SIX = [...LEFT, 'fan'];
  const desk = deskWith(SIX);
  const desktop = desk.wins.target.size();
  desk.done();
  const narrow = deskWith(SIX, true);
  try {
    assert.equal(desktop, 'm', 'desk: target keeps m');
    assert.equal(narrow.wins.target.size(), 's', 'narrow: target fits down to its narrow min');
    assert.equal(narrow.wins.disturb.size(), 'm', 'disturb keeps its narrow min (m)');
  } finally { narrow.done(); }
});

test('a strip tile takes no room in a column: with the instruments in the strip, a window that fits its column keeps its size', () => {
  // six collapsed tiles would be 300 px more under the column if they stacked in it: the power window (m) would then be fitted down
  const { wins, done } = deskWith(['power', 'drives', 'tracking', 'time', 'camera'], true);
  try {
    assert.equal(wins.power.size(), 'm', 'power keeps m');
    assert.equal(wins.camera.size(), 'c', 'a tile is collapsed');
  } finally { done(); }
});

test('a strip tile grows in place: its press changes its size and saves nothing (the user\'s layout is for the columns)', () => {
  const { wins, desk, done } = deskWith(['drives'], true);
  try {
    SAVED.length = 0;
    wins.drives.root.querySelector('.grow').click();
    assert.equal(wins.drives.size(), 'l', 'the grow press from collapsed goes to the largest size');
    assert.deepEqual(SAVED.filter((k) => k.startsWith('test.desk.')), [], 'a tile\'s size is not the user\'s saved layout');
    assert.ok(desk, 'the desk is still there');
  } finally { done(); }
});

test('the safety window stays above the others after they are lifted (the z of a lifted window is 1000 + its own only for power)', () => {
  const { wins, done } = deskWith(['power', 'target', 'pitcher']);
  const press = (w) => w.root.dispatchEvent(new Event('pointerdown'));
  try {
    press(wins.power); press(wins.target); press(wins.pitcher);
    const z = (w) => Number(w.root.style.getPropertyValue('--win-z'));
    assert.ok(z(wins.power) >= 1000, `power ${z(wins.power)}`);
    assert.ok(z(wins.power) > z(wins.target) && z(wins.power) > z(wins.pitcher), 'power is above every lifted window');
  } finally { done(); }
});

const rect = (w) => ['--win-x', '--win-y', '--win-w', '--win-h'].map((k) => w.root.style.getPropertyValue(k)).join(',');
const grow = (w) => w.root.querySelector('.grow').click();
const alarms = () => document.body.textContent.match(/no room: [a-z]+/g) ?? [];
test('a strip tile grows where there is room: its size is set, the column window keeps its rectangle, and the tile sits below it in the strip', () => {
  window.innerHeight = 1600; // room for a 600 px tile under a 340 px column window
  const { wins, done } = deskWith(['power', 'drives'], true);
  try {
    const before = rect(wins.power);
    grow(wins.drives);
    assert.equal(wins.drives.size(), 'l', 'the grow sets the largest size');
    assert.equal(rect(wins.power), before, 'the column window keeps its rectangle');
    assert.ok(num(wins.drives.root.style.getPropertyValue('--win-y')) > num(wins.power.root.style.getPropertyValue('--win-y')) + HEIGHT.m, 'the tile is under the column, in the strip');
    assert.deepEqual(alarms(), [], 'no alarm');
  } finally { window.innerHeight = 800; done(); }
});

test('a strip tile whose grow has no room is restored (its size and the column windows\' sizes) and the desk says so', () => {
  const { wins, done } = deskWith(['power', 'drives'], true);
  try {
    const before = rect(wins.power), sizeBefore = wins.power.size();
    grow(wins.drives);
    assert.equal(wins.drives.size(), 'c', 'the tile is collapsed again');
    assert.equal(wins.power.size(), sizeBefore, 'the column window is not shrunk by the refused grow');
    assert.equal(rect(wins.power), before, 'the column rectangle is unchanged');
    assert.ok(alarms().includes('no room: drives'), `the desk says so: ${alarms()}`);
  } finally { done(); }
});

test('open brings a window\'s content in sight: a folded one unfolds, and it lies over the others', () => {
  const { wins, done } = deskWith(['target', 'pitcher']);
  const z = (w) => Number(w.root.style.getPropertyValue('--win-z'));
  try {
    wins.pitcher.root.dispatchEvent(new Event('pointerdown'));
    assert.ok(z(wins.pitcher) > z(wins.target));
    wins.target.open();
    assert.ok(z(wins.target) > z(wins.pitcher));
    assert.notEqual(wins.target.size(), 'c');
  } finally { done(); }
});

test('a window the user placed that grows moves what it covers aside, and it is back where the user put it when it shrinks', () => {
  window.innerHeight = 1600; // one under the other, with room beside
  const { wins, done } = deskWith(['power', 'target'], false, { power: ['s', 'm'], target: ['s', 'm'] });
  const boxOf = (w) => { const b = w.root.getBoundingClientRect(); return { x: b.x, y: b.y, w: b.width, h: b.height }; };
  const content = (w, more) => { w.root.dataset.more = more; observed.get(w.root)(); };
  try {
    for (const w of [wins.power, wins.target])
      w.root.querySelector('.grow').click(); // sized by the user: both are the user's now
    for (const w of [wins.power, wins.target])
      content(w, 0);
    const home = boxOf(wins.target), power = boxOf(wins.power);
    assert.equal(hit(home, power), false);
    content(wins.power, 300);
    assert.equal(hit(boxOf(wins.target), boxOf(wins.power)), false);
    assert.notDeepEqual(boxOf(wins.target), home);
    assert.deepEqual([boxOf(wins.power).x, boxOf(wins.power).y], [power.x, power.y]);
    content(wins.power, 0);
    assert.deepEqual(boxOf(wins.target), home);
  } finally { window.innerHeight = 800; done(); }
});

test('the desk to a few windows alone: they take the room at their own size, the others stand aside whatever their panels say, and all come back as they were', () => {
  const { desk, wins } = deskWith(['power', 'target', 'spare', 'pitcher', 'disturb', 'tracking', 'time', 'camera']);
  const at = () => Object.fromEntries(Object.entries(wins).map(([id, w]) => [id, [w.root.hidden, w.root.dataset.size]]));
  wins.camera.show(false);
  const was = at();
  const recorded = (id) => !!layoutOf(id)?.recorded;
  desk.only(recorded);
  assert.deepEqual(Object.keys(wins).filter((id) => !wins[id].root.hidden), ['tracking', 'time']);
  for (const id of ['tracking', 'time']) assert.equal(wins[id].root.dataset.size, layoutOf(id).size, `${id}: its own size, not the one the crowd folded it to`);
  wins.camera.show(true);
  wins.target.show(false);
  assert.deepEqual([wins.camera.root.hidden, wins.target.root.hidden], [true, true]);
  desk.only((id) => recorded(id) || id === 'power');
  assert.deepEqual(Object.keys(wins).filter((id) => !wins[id].root.hidden), ['power', 'tracking', 'time']);
  wins.camera.show(false);
  wins.target.show(true);
  desk.only(null);
  assert.deepEqual(at(), was);
  desk.dispose();
});
