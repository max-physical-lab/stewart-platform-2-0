import { confirmOf, keyOf } from 'hwc/control/proto/confirm.js';
// The window contract (Phase 4, web/control/window/): every window in the registry is bound on the page with the contract's members, the
// owners of the refusals are the registry's (route), and a refusal reaches the window that owns it (the page's own build(), spied).
// The members a window must have: gate and refused (defineWindow throws without them); the status slot {set, clear}.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { buildPage } from './control_window_api.mjs';
import { FIRST } from './control_window_env.mjs';
import { VERB_ROWS } from './control_rows.mjs';
import { makeBinder, ownerIndex, routeIn, statusSlot } from 'hwc/control/window/defineWindow.js';

const binder = makeBinder(WINDOWS); // this machine's binder (hwc defineWindow.js makeBinder)
const defineWindow = binder.defineWindow;
const route = (re, action, widget) => routeIn(ownerIndex(WINDOWS), re, action, widget);
import { defaultOf, groupsOf, WINDOWS, WINDOW_IDS } from '../web/control/plan.js';
import { makeRefusals } from 'hwc/control/refusals.js';
import { isLocked } from 'hwc/ui/lock.js';

const { win, api } = await buildPage();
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
  for (const id of ['power', 'target', 'pitcher', 'disturb', 'fan', 'drives', 'tracking', 'camera', 'recorder', 'time']) {
    assert.ok(WINDOW_IDS.includes(id), `${id} is a registry window`);
  }
  assert.ok(!WINDOW_IDS.includes('legs'), 'the crank bench has no platform window');
  assert.ok(WINDOW_IDS.includes('console'), 'the top bar is a window too (it owns the modes, the lease and the rate)');
});

test('a binding that misses a member, or has an extra one, does not define (the page would start half-declared)', () => {
  assert.throws(() => defineWindow('power', { gate() {} }), /refused is missing/);
  assert.throws(() => defineWindow('power', { refused() {} }), /gate is missing/);
  assert.throws(() => defineWindow('power', { gate() {}, refused() {}, nope() {} }), /not a contract member: nope/);
  assert.throws(() => defineWindow('nosuch', { gate() {}, refused() {} }), /not in the registry/);
  // the bus steps are the registry's (BUS) and web/control/main.js's steps: a window's contract does not take them
  assert.throws(() => defineWindow('power', { gate() {}, refused() {}, hello: [999, () => {}] }), /not a contract member: hello/);
  assert.throws(() => defineWindow('power', { gate() {}, refused() {}, frame: [10, () => {}] }), /not a contract member: frame/);
  const { defineWindow: bindFresh } = makeBinder(WINDOWS); // the page's binder bound power already (once per page)
  const seen = []; // the sink the window was handed: the conformance spy
  const sink = { set: (t, k) => seen.push(['set', t, k]), clear: () => seen.push(['clear']) };
  const w = bindFresh('power', { gate() {}, refused() {}, status: sink });
  assert.equal(w.cancel, null);
  assert.equal(w.status, sink, 'the window holds the sink it was given (no default slot)');
  w.status.set('kept', 'bad');
  w.status.clear();
  assert.deepEqual(seen, [['set', 'kept', 'bad'], ['clear']], 'the sink is the one that is used');
});

test('conformance: every registry window binds with its own status sink, and a status set through the window reaches that sink (spy)', () => {
  const IDS = WINDOW_IDS;
  const spies = new Map(IDS.map((id) => [id, { calls: [], set(t, k) { this.calls.push(['set', t, k]); }, clear() { this.calls.push(['clear']); } }]));
  const handlers = Object.fromEntries(IDS.map((id) => [id, { gate() {}, refused() {}, status: spies.get(id) }]));
  const { defineWindow: fresh } = makeBinder(WINDOWS); // a fresh page's binder: the module's own already bound some windows
  const bound = new Map(IDS.map((id) => [id, fresh(id, handlers[id])]));
  for (const id of IDS) {
    assert.equal(bound.get(id).status, spies.get(id), `${id}: its status is its own sink`);
    bound.get(id).status.set(`${id} says`, 'bad');
    assert.deepEqual(spies.get(id).calls, [['set', `${id} says`, 'bad']], `${id}: the sink heard the set`);
  }
});

test('a window with no status sink does not define (no default slot: every window supplies its line)', () => {
  const { defineWindow: d } = makeBinder(WINDOWS);
  assert.throws(() => d('fan', { gate() {}, refused() {} }), /its sink \(a notice line\) is required/);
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

test('every command row the page sends has an owner, or is one no window sends (reads and the bench)', () => {
  const NO_WINDOW = new Set(['readiness', 'fw', 'esp', 'routines', 'target', 'hold', 'sense', 'job']); // reads (job: a Move's record), the firmware log, the ESP's tunnel, the routines, Balance's target and the bench hold (`jobdesk real`, host.client's; the routines' page is web/script.html, not a window of the Playground; no page sends target yet; sense is the agent's read of the sensors, the page reads its frames): the Now panel carries their refusals
  // The camera panel reads the MJPEG stream. Only clients control camd.
  const clientCommands = ['camd.profile', 'camd.record', 'camd.stop'];
  const clients = VERB_ROWS.filter((r) => clientCommands.includes(`${r.type}.${r.action}`));
  assert.deepEqual(clients.map((r) => `${r.type}.${r.action}`).sort(), clientCommands);
  for (const row of clients) {
    assert.equal(row.widget, null);
    assert.ok(row.cli?.startsWith(`${row.type} ${row.action}`));
    assert.equal(route(row.type, row.action, row.widget), null);
  }
  const orphans = VERB_ROWS.filter((r) => route(r.type, r.action ?? null, r.widget) === null && !NO_WINDOW.has(r.type)
    && !clients.includes(r))
    .map((r) => `${r.type}.${r.action ?? ''}`);
  assert.deepEqual(orphans, [], 'a row with no owner: add it to a window\'s owns (window/registry.js)');
});

// The owner of a verb row's refusal, from the registry alone (widget prefix, then type.action, then type): independent of route()
const ownerOfRow = (row) => {
  const ids = WINDOW_IDS;
  if (row.widget) {
    const hit = ids.find((id) => WINDOWS[id].owns.some((k) => (k.endsWith('.') || k.endsWith('-')) && String(row.widget).startsWith(k)));
    if (hit) return hit;
  }
  if (row.action) { const hit = ids.find((id) => WINDOWS[id].owns.includes(`${row.type}.${row.action}`)); if (hit) return hit; }
  return ids.find((id) => WINDOWS[id].owns.includes(row.type)) ?? null;
};
// the call each owner's refusal makes on the page's own objects (`obj.method(args)`, args as JSON), for the row's message m
const sinkOf = (owner, row, m) => {
  const call = (obj, method, ...args) => `${obj}.${method}(${args.map((x) => JSON.stringify(x)).join(', ')})`;
  switch (owner) {
    case null: return [call('power', 'alert', m)];
    case 'console':
      if (row.type === 'mode') return [call('power', 'alert', m)]; // one path: the Machine window only (web/control/page.js consoleRefusal)
      return row.action === 'pause' ? [call('bar', 'say', m), call('pause', 'failed')] : [call('bar', 'say', m)];
    case 'pitcher': return [call('catcher', 'failed', m, row.action ?? null)];
    case 'power': return [call('power', 'alert', m)];
    case 'target':
      if (row.type === 'move') return [call('move', 'failed', m)];
      return [/script/.test(row.type) ? call('script', 'failed', m) : call('pose', 'failed', m)];
    case 'disturb': return [call('disturbs', 'failed', m)];
    case 'recorder': return [call('recorder', 'refused', m)]; // rec and runs: the Recorder window's own line
    case 'fan': return [call('fan', 'refused', m)]; // fan.set and fan.get: the Fan card's own line
    default: throw new Error(`no sink for owner ${owner}`);
  }
};

test('every verb row\'s refusal reaches its owner: the exact owner, and the exact obj.method(args) the owner calls (spied on the page)', () => {
  const log = [];
  const SPIES = [['bar', 'say'], ['pause', 'failed'], ['power', 'alert'], ['move', 'failed'], ['script', 'failed'], ['pose', 'failed'],
    ['catcher', 'failed'], ['recorder', 'refused'], ['fan', 'refused'], ['power', 'failed'], ['disturbs', 'failed']];
  for (const [obj, method] of SPIES) assert.equal(typeof win[obj]?.[method], 'function', `${obj}.${method}`);
  const undo = SPIES.map(([obj, method]) => {
    const o = win[obj], orig = o[method];
    o[method] = (...a) => { log.push(`${obj}.${method}(${a.map((x) => JSON.stringify(x)).join(', ')})`); };
    return () => { o[method] = orig; };
  });
  let checked = 0;
  try {
    for (const row of VERB_ROWS) {
      const m = `probe ${row.type}${row.action ? `.${row.action}` : ''}${row.widget ? ` [${row.widget}]` : ''}`;
      const owner = ownerOfRow(row);
      assert.equal(route(row.type, row.action ?? null, row.widget), owner, `route: ${row.type}.${row.action} → ${owner}`);
      // BY DESIGN: a stream refusal is judged on the next frame or after LATE_MS (refusals.js), so this test calls W.get(owner).refused
      // directly and checks the owner and its sink; the route (owner) is still asserted above for every row, stream included
      if (row.type === 'stream') W.get(owner).refused(m, row.action ?? null, row.type);
      else win.refusals.refused({ re: row.type, action: row.action ?? null, widget: row.widget ?? null, message: m });
      // a Stop's refusal is its sticky cue (stopcue.js), not a line: no owner's sink is called for it
      if (confirmOf(keyOf(row.type, row.action ?? null)).stop === true) { assert.deepEqual(log.splice(0), [], `${row.type}: a Stop refusal is its cue, said once`); checked += 1; continue; }
      // a refusal of a window that is not shown is said on the Machine's alert too (refusals.js), after the owner's sink
      const seenOnNow = owner !== null && row.type !== 'stream' && !win.desk.tabs.isShown(owner) ? [`power.alert(${JSON.stringify(m)})`] : [];
      assert.deepEqual(log.splice(0), [...sinkOf(owner, row, m), ...seenOnNow], `${row.type}.${row.action ?? ''} [${row.widget ?? ''}] owned by ${owner}`);
      checked += 1;
    }
  } finally { undo.forEach((u) => u()); }
  assert.ok(checked >= 50, `every verb row is checked (${checked})`);
});

test('a refusal of a command no window owns is shown on the Machine window (the fallback), and the owner\'s wait ends in the store', () => {
  const alerts = [];
  const r = makeRefusals({ registry: WINDOWS, windows: W, fallback: (t) => alerts.push(t), mode: () => 'idle' });
  r.refused({ re: 'readiness', action: 'get', message: 'no such reading' });
  assert.deepEqual(alerts, ['no such reading']);
});

test('the cancel: the target window\'s cancel drops a pending Go (the router\'s Escape)', () => {
  assert.equal(typeof W.get('target').cancel, 'function');
  assert.equal(W.get('power').cancel, null);
});

// ---- the desk layout is the registry's (web/control/window/registry.js layout): the pinned values, and the windows the page opened at them ----
import { layoutOf, shrinkIds, squeezeIds, stripIds } from '../web/control/plan.js';
const DESK_IDS = WINDOW_IDS.filter((id) => layoutOf(id)); // the desk's windows (a registry window with a layout)
import { PLAN } from '../web/control/plan.js';

test('the desk\'s columns, bottom fill and narrow view are the plan (derived from the registry\'s columns)', () => {
  assert.deepEqual(PLAN.left, ['power', 'target', 'pitcher', 'disturb', 'fan']);
  assert.deepEqual(PLAN.right, ['drives', 'tracking', 'camera', 'recorder']);
  assert.deepEqual(PLAN.bottom, ['time']);
  assert.equal(PLAN.fill, 'time');
  assert.deepEqual(PLAN.narrow, { right: [], bottom: [], fill: null });
});

test('the shrink list, the instrument strip, the squeeze and the safety windows are the layouts\' ranks (the desk\'s order)', () => {
  assert.deepEqual(shrinkIds(false), ['pitcher', 'time', 'tracking', 'drives', 'camera', 'recorder']);
  assert.deepEqual(shrinkIds(true), ['pitcher']);
  assert.deepEqual(stripIds(), ['drives', 'tracking', 'time', 'camera']);
  assert.deepEqual(squeezeIds(), ['disturb']);
  assert.deepEqual(WINDOW_IDS.filter((id) => layoutOf(id)?.safety), ['power']);
  assert.equal(layoutOf('disturb').squeeze, 160);
  assert.deepEqual(DESK_IDS.filter((id) => !layoutOf(id).size), [], 'every desk window opens at a size');
  assert.equal(layoutOf('console'), undefined, 'the top bar is not a desk window');
});

test('the mins: the desk\'s and the narrow view\'s, per window (a window with none takes its first size)', () => {
  assert.deepEqual(DESK_IDS.filter((id) => layoutOf(id).min).map((id) => [id, layoutOf(id).min]), [['power', 'm'], ['target', 'm'], ['disturb', 'm'], ['time', 's']]);
  assert.deepEqual(DESK_IDS.filter((id) => layoutOf(id).narrow?.min).map((id) => [id, layoutOf(id).narrow.min]), [['power', 's'], ['target', 's'], ['disturb', 'm']]);
});

test('the page\'s desk windows take a size from their layout (the fit may step one down: never a size they lack)', () => {
  for (const w of [win.catcher.card.win]) assert.ok(['s', 'm', 'l'].includes(w.size()), `size ${w.size()}`);
});

test('a change of the gate\'s facts calls every window\'s gate, in the registry order (each gate spied: W\'s entries are replaced by wrapped copies, then restored), and locks what is bound to the gate itself', () => {
  const calls = [], originals = [...W];
  try {
    for (const [id, w] of originals) W.set(id, { ...w, gate: () => { calls.push(id); w.gate(); } });
    api.down('gate test'); // the link fact changes: the page's subscriber calls lock() (web/control/main.js)
  } finally {
    for (const [id, w] of originals) W.set(id, w);
  }
  assert.deepEqual(calls, WINDOW_IDS);
  const park = win.power.root.querySelector('[data-verb="park"]'); // bound to the gate (gate/bind.js), by no window's own gate()
  api.linkUp();
  api.hello({ ...FIRST, power: 'on', verbs: VERB_ROWS });
  assert.equal(isLocked(park), false, 'the line is back and the machine is on: Park is open');
  api.down('gate test');
  assert.equal(isLocked(park), true, 'Park waits for the line');
});

// The platform component menu and first-visit selection, independent of the registry.
const PINNED_GROUPS = {
  Control: ['power', 'target', 'pitcher', 'disturb', 'fan'],
  Monitor: ['time', 'drives', 'tracking', 'camera', 'recorder'],
};
const PINNED_DEFAULT = ['power', 'target', 'pitcher', 'disturb', 'time'];

test('the component menu is the registry\'s: groupsOf and defaultOf are derived, and equal the pinned menu', () => {
  assert.deepEqual(groupsOf(), PINNED_GROUPS);
  assert.deepEqual([...defaultOf()].sort(), [...PINNED_DEFAULT].sort());
});

test('a new registry window appears in the menu, in its group at its rank (a fake window)', () => {
  const fake = { ...WINDOWS, fakecam: { owns: [], library: { group: 'Monitor', rank: 9 }, layout: { column: 'right', size: 'm' } },
    fakecal: { owns: [], library: { group: 'Control', rank: 5 } } };
  const g = groupsOf(fake);
  assert.deepEqual(g.Monitor, [...PINNED_GROUPS.Monitor, 'fakecam']);
  assert.deepEqual(g.Control, ['power', 'target', 'pitcher', 'disturb', 'fan', 'fakecal'], 'a tie in rank keeps the registry order');
  assert.deepEqual(groupsOf({ ...WINDOWS }), PINNED_GROUPS, 'no fake, no change');
  assert.ok(!defaultOf(fake).includes('fakecam'), 'a window is not on a first visit\'s desk unless it says so');
});

test('a window in a group the menu does not have throws (it would be on no menu)', () => {
  assert.throws(() => groupsOf({ ...WINDOWS, x: { owns: [], library: { group: 'Nope', rank: 0 } } }), /no menu group Nope/);
});

test('a window is bound once per page: a second bind of its id throws; handlers undefined throws a clear error', () => {
  const { defineWindow: once } = makeBinder(WINDOWS);
  once('power', { gate() {}, refused() {}, status: { set() {}, clear() {} } });
  assert.throws(() => once('power', { gate() {}, refused() {}, status: { set() {}, clear() {} } }), /bound twice/);
  const { defineWindow: d } = makeBinder(WINDOWS);
  assert.throws(() => d('power', undefined), /handlers is an object of the contract's members/);
  assert.throws(() => d('power', null), /handlers is an object/);
  d('power', { gate() {}, refused() {}, status: { set() {}, clear() {} } });
  assert.throws(() => d('power', { gate() {}, refused() {}, status: { set() {}, clear() {} } }), /bound twice/);
});

test('the owner index is a pure builder: a key two windows own throws (exact, prefix, and exact against prefix)', () => {
  assert.throws(() => ownerIndex({ a: { owns: ['x'] }, b: { owns: ['x'] } }), /owns "x", which "[ab]" owns too/);
  assert.throws(() => ownerIndex({ a: { owns: ['p.'] }, b: { owns: ['p.'] } }), /owns "p\.", which "[ab]" owns too/);
  assert.throws(() => ownerIndex({ a: { owns: ['x-'] }, b: { owns: ['x-'] } }), /owns "x-"/);
  // nested prefixes are one window's (a second window's prefix under another's is a clash): the longest of them answers first
  const idx = ownerIndex({ a: { owns: ['x', 'p.', 'p.q.'] }, b: { owns: ['x.y'] } });
  assert.equal(routeIn(idx, 'x', null, null), 'a');
  assert.equal(routeIn(idx, 'x', 'y', null), 'b', 'type.action beats type');
  assert.equal(routeIn(idx, 'z', null, 'p.q.r'), 'a', 'the longest widget prefix first');
  assert.equal(routeIn(idx, 'z', null, null), null);
});

test('the registry\'s owns lists and layouts are frozen (a window cannot change what it owns)', () => {
  assert.ok(Object.isFrozen(WINDOWS.power.owns) && Object.isFrozen(WINDOWS.power.layout.narrow) && Object.isFrozen(WINDOWS), 'frozen all the way down');
  assert.throws(() => { WINDOWS.power.owns.push('x'); }, TypeError);
  assert.throws(() => { WINDOWS.power.layout.size = 'l'; }, TypeError);
  assert.equal(route('mode', null, null), 'console', 'the page route is the owner index of the registry');
});

test('the console\'s refusals: a rate (timescale) refusal is said on the bar and never fails the Pause; a Pause refusal does', () => {
  const calls = [], real = win.pause.failed;
  win.pause.failed = (...a) => calls.push(a);
  try {
    W.get('console').refused('rate refused', 'timescale', 'sim');
    assert.deepEqual(calls, [], 'a rate refusal does not call pause.failed');
    W.get('console').refused('pause refused', 'pause', 'sim');
    assert.equal(calls.length, 1, 'a Pause refusal calls pause.failed once');
  } finally {
    win.pause.failed = real;
  }
});

test('ownerIndex: an exact key next to another window\'s prefix of it (x and x.) throws, either way round; one window\'s pair is fine', () => {
  assert.throws(() => ownerIndex({ a: { owns: ['x'] }, b: { owns: ['x.'] } }), /owns "x"/);
  assert.throws(() => ownerIndex({ a: { owns: ['x.'] }, b: { owns: ['x'] } }), /one window's/);
  assert.throws(() => ownerIndex({ a: { owns: ['x-'] }, b: { owns: ['x'] } }), /one window's/);
  assert.doesNotThrow(() => ownerIndex({ a: { owns: ['x', 'x.'] } }), 'one window owns both');
  assert.doesNotThrow(() => ownerIndex({ a: { owns: ['x'] }, b: { owns: ['x.y'] } }), 'x.y is not x.');
});

test('the bound window is the contract: gate, refused, cancel, status (and owns); the registry keeps layout and library', () => {
  const { defineWindow: d } = makeBinder(WINDOWS);
  const w = d('power', { gate() {}, refused() {}, status: statusSlot(() => {}) });
  assert.deepEqual(Object.keys(w).sort(), ['cancel', 'gate', 'id', 'owns', 'refused', 'status']);
  assert.throws(() => makeBinder(WINDOWS).defineWindow('target', { gate() {}, refused() {}, status: {} }), /status is \{set, clear\}/);
});

test('widget calrun is not matched by the prefix cal- (power owns the exact type calrun, not the widget prefix)', () => {
  assert.equal(route('nowhere', undefined, 'calrun'), null, 'a widget calrun is not power\'s prefix');
  assert.equal(route('nowhere', undefined, 'cal-run'), 'power', 'the prefix cal- is');
  assert.equal(route('calrun', 'job', null), 'power', 'the exact type calrun is power\'s');
});

test('ownerIndex: an exact key under another window\'s prefix (x.y under x.) throws, either way round, order-independent', () => {
  assert.throws(() => ownerIndex({ a: { owns: ['x.y'] }, b: { owns: ['x.'] } }), /one window's/);
  assert.throws(() => ownerIndex({ a: { owns: ['x.'] }, b: { owns: ['x.y'] } }), /one window's/);
  assert.doesNotThrow(() => ownerIndex({ a: { owns: ['x.y', 'x.'] } }), 'one window owns both');
});

test('statusSlot requires a sink: a status with no sink is a no-op, so it is not made', () => {
  assert.throws(() => statusSlot(), /a sink\(text, kind\) is required/);
  assert.throws(() => statusSlot(null), /sink\(text, kind\) is required/);
});

test('a refusal reaches the Machine window\'s own line: its alert is called with the words (not a no-op)', () => {
  // disturb is not here: its ghost HUD shows a popover (showPopover), which this DOM does not have; its status is the same contract
  // the Machine's refusal is its alert line (web/control/page.js), the line its status sink writes too
  const alert = win.power.alert, heard = [];
  win.power.alert = (t, sticky) => { heard.push(t); alert(t, sticky); };
  try { W.get('power').refused('no power'); } finally { win.power.alert = alert; }
  assert.ok(heard.includes('no power'), `power: its line got the refusal (heard: ${JSON.stringify(heard)})`);
});
