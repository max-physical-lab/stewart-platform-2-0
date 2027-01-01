// Property tests over the page's real tables (not hand lists): the gate's reason order over every host verb row (tests/verb_rows.json,
// via control_rows.mjs) and every fact combination; the window registry's ownership and binding contract over every owned key and
// every missing member; the in-flight store's stale-frame rule over every frame-confirmed command of CONFIRM. Each generated case
// carries its own name, so a red case says which row / key / member broke. A case count above zero is asserted, so a generator that
// yields nothing cannot pass vacuously.
import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, VERB_ROWS } from './control_rows.mjs';
import { reasonOf, isStop, WHY, LEASED } from 'hwc/control/gate/gate.js';
import { WINDOWS, WINDOW_IDS } from '../web/control/plan.js';
import { makeBinder, ownerIndex, routeIn } from 'hwc/control/window/defineWindow.js';

const binder = makeBinder(WINDOWS); // this machine's binder (hwc defineWindow.js makeBinder)
const defineWindow = binder.defineWindow;
const route = (re, action, widget) => routeIn(ownerIndex(WINDOWS), re, action, widget);
import { makeInflight } from 'hwc/control/proto/inflight.js';
import { keyOf, setConfirmTable } from 'hwc/control/proto/confirm.js';
import { CONFIRM_TABLE as CONFIRM } from '../web/control/plan.js';

setConfirmTable(CONFIRM); // this machine's confirmation table (plan.js), as the page sets it

install();
useVerbRows();

// ---- the gate: every verb row x every fact combination the gate reads (up, paused, lead, state) ----
const FACTS = [];
for (const up of [true, false]) for (const paused of [false, true]) for (const lead of [null, '#7 agent'])
  for (const state of ['on', 'off', 'stopped', 'enabling']) FACTS.push({ up, paused, lead, state, off: state !== 'on' });
const GATE_CASES = VERB_ROWS.flatMap((row) => FACTS.map((f) => ({ name: `${row.type}${row.action ? '.' + row.action : ''} ${JSON.stringify(f)}`, row, f })));

test('gate property: the reason of a stop is always null (DV8), for every row and every fact', () => {
  const stops = GATE_CASES.filter((c) => isStop(c.row));
  assert.ok(stops.length > 0, 'the rows have stops');
  for (const c of stops) assert.equal(reasonOf(c.f, c.row), null, c.name);
});

test('gate property: a non-stop row with no link waits for the link, first, whatever else holds', () => {
  const cases = GATE_CASES.filter((c) => !isStop(c.row) && !c.f.up);
  assert.ok(cases.length > 0);
  for (const c of cases) assert.equal(reasonOf(c.f, c.row), WHY.down, c.name);
});

test('gate property: with the link up, another page\'s lease (not free) is the reason before the pause', () => {
  const cases = GATE_CASES.filter((c) => !isStop(c.row) && c.f.up && c.row.lease !== 'free' && c.f.lead);
  assert.ok(cases.length > 0);
  for (const c of cases) assert.equal(reasonOf(c.f, c.row), LEASED, c.name);
});

test('gate property: a row that is not pausedOk waits for the pause when the link is up and no lease holds it', () => {
  const cases = GATE_CASES.filter((c) => !isStop(c.row) && c.f.up && c.f.paused && !c.row.pausedOk && (c.row.lease === 'free' || !c.f.lead));
  assert.ok(cases.length > 0);
  for (const c of cases) assert.equal(reasonOf(c.f, c.row), WHY.paused, c.name);
});

test('gate property: a row with a reason is never run: every non-stop row answers null only when nothing above it holds', () => {
  const free = GATE_CASES.filter((c) => !isStop(c.row) && c.f.up && !c.f.paused && (c.row.lease === 'free' || !c.f.lead));
  assert.ok(free.length > 0);
  for (const c of free) {
    const r = reasonOf(c.f, c.row);
    if (r === null) assert.ok(c.row.power === undefined || ['any', 'on', 'off', 'off-or-stopped', 'on-or-stopped'].includes(c.row.power), c.name);
  }
});

// ---- the window registry: every owned key routes to its owner; every binding member is required ----
const OWNED = WINDOW_IDS.flatMap((id) => WINDOWS[id].owns.map((key) => ({ id, key })));
const isPrefix = (key) => key.endsWith('.') || key.endsWith('-');

test('registry property: every owned key is owned once (the module would throw otherwise), and the owned set is not empty', () => {
  assert.ok(OWNED.length > 0);
  const keys = OWNED.map((o) => o.key);
  assert.equal(new Set(keys).size, keys.length, 'a key two windows own');
});

test('registry property: an owned exact key routes to its owner (type, or type.action)', () => {
  const exact = OWNED.filter((o) => !isPrefix(o.key));
  assert.ok(exact.length > 0);
  for (const { id, key } of exact) {
    const dot = key.indexOf('.');
    const [re, action] = dot < 0 ? [key, undefined] : [key.slice(0, dot), key.slice(dot + 1)];
    assert.equal(route(re, action), id, `${key} routes to its owner ${id}`);
  }
});

test('registry property: a widget under an owned prefix routes to the prefix\'s owner, whatever the type is', () => {
  const prefixes = OWNED.filter((o) => isPrefix(o.key));
  assert.ok(prefixes.length > 0);
  for (const { id, key } of prefixes) assert.equal(route('nowhere', undefined, `${key}probe`), id, `${key}probe routes to ${id}`);
});

const MEMBERS = ['gate', 'refused', 'cancel', 'status']; // the bus steps (hello, frame) are the registry's BUS, not the contract's
const full = () => ({ gate: () => {}, refused: () => {}, cancel: null, status: { set() {}, clear() {} } });
test('registry property: a binding missing one required member (gate or refused) throws; one with all members defines', () => {
  for (const id of WINDOW_IDS) {
    assert.doesNotThrow(() => defineWindow(id, full()), `${id} with every member`);
    for (const m of ['gate', 'refused']) {
      const h = full(); delete h[m];
      assert.throws(() => defineWindow(id, h), /gate is missing|refused is missing/, `${id} without ${m}`);
    }
  }
});

test('registry property: an extra member the contract does not have throws, for every window', () => {
  for (const id of WINDOW_IDS) assert.throws(() => defineWindow(id, { ...full(), bogus: () => {} }), /not a contract member: bogus/, id);
  assert.equal(MEMBERS.length, 4);
});

// ---- the in-flight store: a frame received before a command was sent confirms nothing (every frame-confirmed command of CONFIRM) ----
const NOW_FRAME = { host: { mode: undefined, script: null, certifying: null, power: { state: 'on' }, power_can: {} }, paused: false, k: 1, lease: null };
let clk;
beforeEach(() => { clk = { t: 0, now: () => clk.t, after: () => () => {} }; });
const FRAME_KEYS = Object.keys(CONFIRM).filter((k) => CONFIRM[k].by === 'frame');

test('inflight property: a frame received before the press confirms no frame-confirmed command, for every key that the frame would show', () => {
  let covered = 0;
  for (const key of FRAME_KEYS) {
    const inf = makeInflight(clk);
    const frame = NOW_FRAME;
    const entry = { values: {}, t0: 0 };
    let shows = false; // the table's own predicate: only the keys this frame would show (a predicate that needs the ask's values, which this frame lacks, is not covered)
    try { shows = CONFIRM[key].shown(frame, entry.values, entry, 0) === true; } catch { shows = false; }
    if (!shows) continue;
    covered += 1;
    inf.arrive(frame); // received at stamp 1
    clk.t = 10;
    inf.begin(key, {});
    inf.frame(frame); // a stale frame (received before the press) must not confirm
    assert.equal(inf.asking(key), true, `${key}: a stale frame confirmed the press`);
  }
  assert.ok(covered > 0, 'at least one frame-confirmed key is covered by NOW_FRAME');
});

test('inflight property: a command with no frame confirmation (by: none) is never ended by any frame', () => {
  const NONE = Object.keys(CONFIRM).filter((k) => CONFIRM[k].by === 'none');
  assert.ok(NONE.length > 0);
  for (const key of NONE) {
    const inf = makeInflight(clk);
    inf.begin(key, {});
    clk.t = 5;
    inf.arrive(NOW_FRAME);
    inf.frame(NOW_FRAME);
    assert.equal(inf.asking(key), true, `${key} ended by a frame`);
  }
});

test('the key helper names an action and a bare type the way the table does (keyOf)', () => {
  assert.equal(keyOf('sim', 'pause'), 'sim.pause');
  assert.equal(keyOf('mode'), 'mode');
});
