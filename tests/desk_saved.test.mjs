// The desk's saved layout and planners (web/control/win/saved.js, web/control/win/arrange.js), characterized on their own: what the user moved is written
// under its key and reads back through loadPlan; the windows that went are forgotten; a shrink never takes a window the user sized; the
// floor is never 'c'; a clear that moves a window saves the layout. desk_layout.test.mjs covers the whole desk.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const mem = new Map();
const ls = { getItem: (k) => (mem.has(k) ? mem.get(k) : null), setItem: (k, v) => mem.set(k, String(v)), removeItem: (k) => mem.delete(k) };
Object.defineProperty(globalThis, 'localStorage', { value: ls, configurable: true });
if (globalThis.window) Object.defineProperty(globalThis.window, 'localStorage', { value: ls, configurable: true });
const { savePlan, loadPlan } = await import('../web/control/win/saved.js');
const { floor, resolve, shrinkable } = await import('../web/control/win/arrange.js');

const A = { h: "l", v: "t", x: 1, y: 2 }, B = { h: "r", v: "b", x: 30, y: 40 };
const win = (id, anchor, size) => ({ id, anchor, size, root: { hidden: false } });
const rect = (x, y, w, h) => ({ getBoundingClientRect: () => ({ left: x, top: y, width: w, height: h }), style: {}, dataset: {} });

test('a window the user moved is written under its key and reads back through loadPlan', () => {
  const out = savePlan('k.moved', null, new Map([['a', {}]]), [win('a', A, 'm')], 'a');
  assert.deepEqual(out, { a: { a: A, s: 'm' } });
  assert.deepEqual(loadPlan('k.moved'), out, 'what was saved is what loads');
});

test('a window that is already the user\'s keeps its anchor when another one moves', () => {
  const prev = { a: { a: A, s: 'm' } };
  const out = savePlan('k.two', prev, new Map([['a', {}], ['b', {}]]), [win('b', B, 's')], 'b');
  assert.deepEqual(out, { a: { a: A, s: 'm' }, b: { a: B, s: 's' } });
});

test('a window that is gone is forgotten; none left is the plan\'s again (null, the key cleared)', () => {
  const out = savePlan('k.gone', { gone: { a: B, s: 's' }, a: { a: A, s: 'm' } }, new Map([['a', {}]]), [win('a', A, 'm')], 'a');
  assert.deepEqual(out, { a: { a: A, s: 'm' } }, 'the window that went is not kept');
  assert.equal(savePlan('k.none', { gone: { a: B, s: 's' } }, new Map(), [], null), null);
  assert.equal(loadPlan('k.none'), null, 'the key is cleared: the default layout comes back');
});

test('loadPlan checks what it reads: an entry without an anchor or a size is dropped', () => {
  ls.setItem('k.junk', JSON.stringify({ a: { a: { q: 1 }, s: 5 } }));
  assert.equal(loadPlan('k.junk'), null);
});

// the planners: a window the user sized is not stepped down to fit; the floor is never the folded 'c'
const ctxOf = (wins, saved, cur) => ({ wins, cur: () => cur, saved: () => saved });
test('shrinkable: a window the user sized is not stepped down; an unsaved one is', () => {
  const w = { id: 'a', size: 'm', sizes: ['c', 's', 'm'], root: { hidden: false } };
  const cur = { shrink: ['a'], left: [], right: [], min: () => undefined };
  assert.equal(shrinkable(ctxOf(new Map([['a', w]]), { a: {} }, cur)), null, 'saved: the user\'s size stands');
  assert.equal(shrinkable(ctxOf(new Map([['a', w]]), null, cur)), w, 'unsaved: it may step down');
});

test('floor: the smallest size the desk fits a window to is never the folded c', () => {
  const w = { id: 'a', size: 'm', sizes: ['c', 's', 'm'] };
  assert.equal(floor(ctxOf(new Map(), null, { min: () => undefined }), w), 1);
});

test('resolve: a clear that moves a window places it and saves the layout', () => {
  const view = { w: 1000, h: 800, top: 0, rtop: 0, fixed: [] };
  const A2 = { id: 'a', anchor: A, size: 'm', root: rect(0, 0, 200, 200) }, B2 = { id: 'b', anchor: B, size: 'm', root: rect(50, 50, 200, 200) };
  const wins = new Map([['a', A2], ['b', B2]]);
  let saves = 0; const placed = [];
  const ctx = { wins, shown: () => [A2, B2], cur: () => ({}), view: () => view, tiles: () => [], saved: () => null, fixed: () => [],
    setSize() {}, place: (w) => placed.push(w.id), save: () => { saves += 1; } };
  assert.equal(resolve(ctx), true);
  assert.ok(placed.length > 0, 'the overlap is cleared by moving a window');
  assert.equal(saves, 1, 'a layout the clear moved is saved');
});
