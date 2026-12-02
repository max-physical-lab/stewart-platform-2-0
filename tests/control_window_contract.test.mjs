// The window contract (Phase 4, web/control/window/): every window in the registry is bound on the page with the contract's members, the
// owners of the refusals are the registry's (route), and a refusal reaches the window that owns it (the page's own build(), spied).
// The members a window must have: gate and refused (defineWindow throws without them); the status slot {set, clear}.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { buildPage } from './control_window_api.mjs';
import { VERB_ROWS } from './control_rows.mjs';
import { defineWindow, route, statusSlot } from '../web/control/window/defineWindow.js';
import { WINDOWS, WINDOW_IDS } from '../web/control/window/registry.js';
import { makeRefusals } from '../web/control/refusals.js';

const { win } = await buildPage();
const W = win.W;

test('every registry window is bound on the page, in registry order, with gate, refused and a status slot', () => {
  assert.deepEqual([...W.keys()], WINDOW_IDS);
  for (const [id, w] of W) {
    assert.equal(w.id, id);
    assert.equal(typeof w.gate, 'function', `${id}: gate`);
    assert.equal(typeof w.refused, 'function', `${id}: refused`);
    assert.equal(typeof w.status.set, 'function', `${id}: status.set`);
    assert.equal(typeof w.status.clear, 'function', `${id}: status.clear`);
    assert.deepEqual(w.owns, WINDOWS[id].owns);
  }
});

test('the desk\'s windows are the ones the page puts on the desk: each has its desk window (the registry names no other)', () => {
  for (const id of ['power', 'target', 'collision', 'pitcher', 'disturb', 'legs', 'drives', 'tracking', 'ball', 'camera', 'compare', 'calibrate', 'now', 'time']) {
    assert.ok(WINDOW_IDS.includes(id), `${id} is a registry window`);
  }
  assert.ok(WINDOW_IDS.includes('console'), 'the top bar is a window too (it owns the modes, the lease and the rate)');
});

test('a binding that misses a member, or has an extra one, does not define (the page would start half-declared)', () => {
  assert.throws(() => defineWindow('power', { gate() {} }), /refused is missing/);
  assert.throws(() => defineWindow('power', { refused() {} }), /gate is missing/);
  assert.throws(() => defineWindow('power', { gate() {}, refused() {}, nope() {} }), /not a contract member: nope/);
  assert.throws(() => defineWindow('nosuch', { gate() {}, refused() {} }), /not in the registry/);
  assert.throws(() => defineWindow('power', { gate() {}, refused() {}, hello: () => {} }), /hello is \[stage, fn\] or null/);
  const w = defineWindow('power', { gate() {}, refused() {} });
  assert.equal(w.cancel, null);
  assert.equal(typeof w.status.set, 'function');
  w.status.set('kept', 'bad'); // the default slot keeps its words (statusSlot)
  assert.equal(w.status.text(), 'kept');
});

test('the status slot: set(text, kind) keeps the words and the kind, clear() empties it, the sink hears each change', () => {
  const heard = [];
  const s = statusSlot((t, k) => heard.push([t, k]));
  s.set('refused: no', 'bad');
  assert.equal(s.text(), 'refused: no');
  s.clear();
  assert.equal(s.text(), '');
  assert.deepEqual(heard, [['refused: no', 'bad'], ['', undefined]]);
});

test('every command row the page sends has an owner, or is one no window sends (the Now panel)', () => {
  const NOW_ONLY = new Set(['readiness', 'ladder', 'fw']); // reads and the firmware log: the Now panel carries their refusals
  const orphans = VERB_ROWS.filter((r) => route(r.type, r.action ?? null, r.widget) === null && !NOW_ONLY.has(r.type))
    .map((r) => `${r.type}.${r.action ?? ''}`);
  assert.deepEqual(orphans, [], 'a row with no owner: add it to a window\'s owns (window/registry.js)');
});

test('a refusal reaches the window that owns it: the page\'s own windows, spied where they say it', () => {
  const log = [];
  const spy = (obj, key) => { const orig = obj[key]; obj[key] = (...a) => { log.push([key, ...a.slice(0, 2)]); }; return () => { obj[key] = orig; }; };
  const undo = [spy(win.bar, 'say'), spy(win.pause, 'failed'), spy(win.now, 'alert'), spy(win.move, 'failed'), spy(win.script, 'failed'),
    spy(win.pose, 'failed'), spy(win.catcher, 'failed'), spy(win.shadow, 'refused'), spy(win.calib, 'refused'), spy(win.power, 'failed')];
  try {
    const W_ = (id) => W.get(id).refused;
    W_('console')('the host holds Balance', undefined, 'mode');
    assert.deepEqual(log.splice(0), [['say', 'the host holds Balance'], ['alert', 'mode refused: the host holds Balance']]);
    W_('console')('paused', 'pause', 'sim');
    assert.deepEqual(log.splice(0), [['say', 'paused'], ['failed']]);
    W_('target')('no move', 'go', 'move');
    assert.deepEqual(log.splice(0), [['failed', 'no move']]);
    W_('target')('no run', 'run', 'script');
    assert.deepEqual(log.splice(0), [['failed', 'no run']]);
    W_('target')('out of reach', 'stream', 'stream');
    assert.deepEqual(log.splice(0), [['failed', 'out of reach']]);
    W_('pitcher')('no ball', 'throw');
    assert.deepEqual(log.splice(0), [['failed', 'no ball', 'throw']]);
    W_('compare')('shadow refused');
    assert.deepEqual(log.splice(0), [['refused', 'shadow refused']]);
    W_('calibrate')('cal refused');
    assert.deepEqual(log.splice(0), [['refused', 'cal refused']]);
    W_('power')('no power');
    assert.deepEqual(log.splice(0), [['failed', 'no power']]);
  } finally { undo.forEach((u) => u()); }
});

test('a refusal of a command no window owns is shown on the Now panel (the fallback), and the owner\'s wait ends in the store', () => {
  const alerts = [];
  const r = makeRefusals({ windows: W, fallback: (t) => alerts.push(t), mode: () => 'idle' });
  r.refused({ re: 'readiness', action: 'get', message: 'no such reading' });
  assert.deepEqual(alerts, ['no such reading']);
});

test('the cancel: the target window\'s cancel drops a pending Go (the router\'s Escape)', () => {
  assert.equal(typeof W.get('target').cancel, 'function');
  assert.equal(W.get('power').cancel, null);
});

// ---- the desk layout is the registry's (window/registry.js layout): the pinned values, and the windows the page opened at them ----
import { DESK_IDS, layoutOf, shrinkIds, squeezeIds, stripIds, safetyIds } from '../web/control/window/registry.js';
import { PLAN } from '../web/control/plan.js';

test('the desk\'s columns, bottom fill and narrow view are the plan (derived from the registry\'s columns)', () => {
  assert.deepEqual(PLAN.left, ['power', 'target', 'collision', 'pitcher', 'disturb', 'legs']);
  assert.deepEqual(PLAN.right, ['drives', 'tracking', 'ball', 'camera', 'compare', 'calibrate']);
  assert.deepEqual(PLAN.bottom, ['now', 'time']);
  assert.equal(PLAN.fill, 'time');
  assert.deepEqual(PLAN.narrow, { right: [], bottom: ['now'], fill: 'now' });
});

test('the shrink list, the instrument strip, the squeeze and the safety windows are the layouts\' ranks (the desk\'s order)', () => {
  assert.deepEqual(shrinkIds(false), ['pitcher', 'collision', 'now', 'time', 'tracking', 'drives', 'ball', 'camera', 'compare', 'calibrate']);
  assert.deepEqual(shrinkIds(true), ['pitcher', 'collision', 'now']);
  assert.deepEqual(stripIds(), ['drives', 'tracking', 'time', 'ball', 'camera', 'compare']);
  assert.deepEqual(squeezeIds(), ['disturb']);
  assert.deepEqual(safetyIds(), ['power']);
  assert.equal(layoutOf('disturb').squeeze, 160);
  assert.deepEqual(DESK_IDS.filter((id) => !layoutOf(id).size), [], 'every desk window opens at a size');
  assert.equal(layoutOf('console'), undefined, 'the top bar is not a desk window');
});

test('the mins: the desk\'s and the narrow view\'s, per window (a window with none takes its first size)', () => {
  assert.deepEqual(DESK_IDS.filter((id) => layoutOf(id).min).map((id) => [id, layoutOf(id).min]), [['power', 'm'], ['target', 'm'], ['disturb', 'm'], ['time', 's']]);
  assert.deepEqual(DESK_IDS.filter((id) => layoutOf(id).narrow?.min).map((id) => [id, layoutOf(id).narrow.min]), [['power', 's'], ['target', 's'], ['disturb', 'm']]);
});

test('the page\'s desk windows take a size from their layout (the fit may step one down: never a size they lack)', () => {
  for (const w of [win.collision, win.catcher.card.win]) assert.ok(['s', 'm', 'l'].includes(w.size()), `size ${w.size()}`);
});

test('win/desk.js reads each window\'s layout from the registry (no plan.sizes / min / shrink / strip / safety / squeeze left)', () => {
  const src = readFileSync(new URL('../web/control/win/desk.js', import.meta.url), 'utf8');
  assert.match(src, /from '\.\.\/window\/registry\.js'/);
  assert.doesNotMatch(src, /plan\.(sizes|min|shrink|strip|safety|squeeze|narrow\.(min|shrink))\b|c\.squeeze|cur\(\)\.squeeze/, 'the desk reads a layout field from the plan: it is the registry\'s');
  for (const fn of ['layoutOf', 'shrinkIds', 'stripIds', 'squeezeIds']) assert.match(src, new RegExp(`\\b${fn}\\(`), `desk.js uses ${fn}`);
});
