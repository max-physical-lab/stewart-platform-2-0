// The control page's window API (Phase 0b: pinned, no behaviour). build() runs as the page runs it (control_window_api.mjs, web/control/main.js's
// own text and imports); what it builds, returns and calls is pinned in control_window_api_data.mjs: each window's members (SNAPSHOT),
// the returned API (API), each unit of build() with its calls in order (UNITS), the desk's allowlists, the event types the page
// listens for (EVENTS), the window members other modules call (CONSUMERS).
// Any drift fails here: update the data in the same commit as the change (Phase 4 replaces it with defineWindow).
// KNOWN LIMITS (not checked here; Phase 4's contract replaces this snapshot):
//  - call ARGUMENTS are not pinned, only callee names: `lead.hello(m.you)` → `m.them`, `pause.hello(m.sim ?? null)` → `pause.hello(m)`
//    and `lockModes(sw, ready, …)` → `null` all stay green.
//  - property reads that are not calls are not pinned (`lead.sent` as a value); desk.tabs is scanned for every use (below).
//  - desk.tabs reached under another name (`{ tabs } = desk`, `const d = desk; d.tabs`) is not scanned: the scan keys on `desk` and
//    `td` (library.js's wrapper of the desk).
//  - rAF-driven paths (a chart's frame, a drag's per-frame stream) never run; the 2D context draws nothing.
//  - consumers: only the modules in CONSUMERS are scanned; a window handed to another module that is not listed is not.
//  - an event type registered later than the page's build (a click on a rebuilt node) is not in EVENTS.
// build()'s locals are pinned by name (the units and their calls): a rename fails UNITS on purpose. Phase 5 moves them into modules
// and replaces this test.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import { compareWindow } from '../web/control/compare/window.js';
import { buildPage, MAIN } from './control_window_api.mjs';
import { FIRST, LINK, LISTENED } from './control_window_env.mjs';
import { API, CONSUMERS, CONSUMER_WINDOWS, DESK, DESK_TABS, DESK_WIN, EVENTS, NOT_WINDOWS, SNAPSHOT, UNITS } from './control_window_api_data.mjs';
import { cleanSource, declaredNames, unitsOf } from './control_window_reach.mjs';

const page = await buildPage();
const { win, imports, app, probe } = page;
const units = unitsOf(MAIN);
// an object build() leaves as a window: not an array, not a function (the local functions are UNITS), not data (NOT_WINDOWS)
const isWindow = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const kindOf = (v) => (typeof v === 'function' ? 'function' : v !== null && typeof v === 'object' ? 'object' : 'value');
// own and inherited string members (a class's methods are on its prototype), with the kind each has on the object
function membersOf(o) {
  const names = new Set();
  for (let p = o; p && p !== Object.prototype && p !== Function.prototype; p = Object.getPrototypeOf(p)) {
    for (const k of Reflect.ownKeys(p)) if (typeof k === 'string' && k !== 'constructor' && k !== 'then') names.add(k);
  }
  return [...names].sort().map((k) => `${k}:${kindOf(o[k])}`);
}
// build()'s units are keyed by their local name (a const of an arrow, a function, a bus registration): a rename shows as old -> new
function sameUnits(want, got) {
  const added = got.filter((x) => !want.includes(x)), removed = want.filter((x) => !got.includes(x));
  if (!added.length && !removed.length) return;
  const change = removed.length === added.length ? removed.map((r, i) => `${r} -> ${added[i]}`).join(', ') : `removed ${removed.join(', ')}; added ${added.join(', ')}`;
  assert.fail(`build()'s units drifted: ${change}. Intended for a local of build(): its locals are pinned by name (control_window_api_data.mjs UNITS,\
 and the calls it reads). Update UNITS in the same commit; Phase 5 moves them into modules and replaces this test.`);
}
// a set comparison that names each member added and each removed (the failure says which)
function sameSet(what, want, got) {
  const added = got.filter((x) => !want.includes(x)), removed = want.filter((x) => !got.includes(x));
  assert.deepEqual({ added, removed }, { added: [], removed: [] }, `${what}: members drifted (added / removed, by name)`);
}
const at = (path) => path.split('.').reduce((o, k) => o?.[k], win);
// a null the page only fills later (the ball of a plant, the Both twin) is read from the object its first use builds
const ALIAS = { ball: probe, twin: win.twin ?? imports.twinBeside(app) };
// the names the units of build() reach: its top-level names, the 3D app, the link, the first hello, the imports
const scope = { ...imports, app, link: LINK, first: FIRST, ...win, ...ALIAS };
const rootOf = (callee) => {
  const [root, ...path] = callee.split('.');
  let base = Object.prototype.hasOwnProperty.call(scope, root) ? scope[root] : globalThis[root];
  for (const k of path) base = base?.[k];
  return base;
};
// build()'s own local arrays (a const of a bus unit): a call on one is an Array method, checked on the prototype (it has no window)
const LOCAL_ROOTS = new Set(['drawn', 'joints', 'q', 'settled']);
// every source file of the page (ui and modules), by its path under web/control
const pageFiles = [];
const walk = (dir) => { for (const f of readdirSync(dir, { withFileTypes: true })) (f.isDirectory() ? walk(new URL(`${f.name}/`, dir)) : pageFiles.push(new URL(f.name, dir))); };
walk(new URL('../web/control/', import.meta.url));
const pageJs = pageFiles.filter((u) => u.pathname.endsWith('.js'));
const rel = (u) => u.pathname.split('/web/control/')[1];

test('SNAPSHOT: every object build() leaves in a top-level name, and the nested objects main.js reaches, with their members', () => {
  const objects = Object.keys(win).filter((k) => isWindow(win[k]) && !NOT_WINDOWS.includes(k));
  sameSet('top-level objects', Object.keys(SNAPSHOT).filter((k) => !k.includes('.')), objects);
  for (const key of Object.keys(SNAPSHOT)) {
    assert.ok(at(key) !== undefined, `${key}: nested path is gone`);
    sameSet(key, SNAPSHOT[key], membersOf(at(key)));
  }
});

test('API: the object build() returns has the keys start.js calls, and only those', () => {
  // the page's callers of its API: start.js, and the readiness router that the boot hands the panels to (earlyready.js)
  const start = readFileSync(new URL('../web/control/start.js', import.meta.url), 'utf8') + readFileSync(new URL('../web/control/earlyready.js', import.meta.url), 'utf8');
  const used = new Set([...start.matchAll(/\bui\??\.(\w+)/g)].map((m) => m[1]));
  sameSet('returned API vs API', API, Object.keys(page.api));
  sameSet('start.js calls vs API', API, [...used]);
  for (const k of API) assert.equal(typeof page.api[k], 'function', `api.${k} is a function`);
});

test('UNITS: build()\'s units are these, in this order (bus.add registrations in the order the page registers them)', () => {
  sameUnits(Object.keys(UNITS), [...units.keys()]);
  assert.deepEqual([...units.keys()], Object.keys(UNITS), 'the units are in the order the table lists them');
  for (const [name, u] of units) {
    const want = UNITS[name];
    if (u.stages) {
      assert.deepEqual(u.stages, Object.keys(want.calls), `${name}: stage keys (hello, frame) drifted`);
      assert.deepEqual(u.calls, want.calls, `${name}: calls per stage drifted`);
    } else {
      assert.deepEqual(u.calls, want, `${name}: calls drifted (in order)`);
    }
  }
});

test('every call of build()\'s units resolves to a function on the page\'s objects (a window member, an import, a global)', () => {
  for (const [name, u] of units) {
    const calls = u.stages ? Object.values(u.calls).flat() : u.calls;
    for (const c of calls) {
      const [root, method] = c.split('.');
      if (c === 'w.gate') continue; // lock()'s loop over W: each window's gate (the contract test spies every one)
      if (c === 'w.status.clear') continue; // clearStatus()'s loop over W: each window's status line (the window contract test reads each one)
      if (LOCAL_ROOTS.has(root)) {
        assert.equal(typeof Array.prototype[method], 'function', `${name}: ${c} is not an Array method (a local array of build())`);
        continue;
      }
      assert.equal(typeof rootOf(c), 'function', `${name}: ${c} is not a function on the page (renamed, removed, or not exposed)`);
    }
  }
});

test('every top-level name build() declares is a snapshot object, a data name or a local unit, and the test can read it', () => {
  const localUnits = [...units.keys()].filter((k) => !k.startsWith('bus:') && k !== 'build' && k !== 'return');
  const known = new Set([...Object.keys(SNAPSHOT).filter((k) => !k.includes('.')), ...NOT_WINDOWS, ...localUnits]);
  const declared = declaredNames(MAIN);
  const unknown = declared.filter((n) => !known.has(n));
  assert.deepEqual(unknown, [], `declared at build()'s top level but in neither SNAPSHOT, NOT_WINDOWS nor the local units: ${unknown.join(', ')}`);
  assert.deepEqual(declared.filter((n) => !(n in win)), [], 'a declared top-level name the expose call does not hand to the test');
});

test('desk and desk.tabs: the members the page has are the members declared; every use of desk.tabs in a module names a declared one', () => {
  sameSet('desk', DESK, membersOf(win.desk).map((m) => m.split(':')[0]));
  sameSet('desk.tabs', DESK_TABS, membersOf(win.desk.tabs).map((m) => m.split(':')[0]));
  // a use is `desk.tabs.<member>` (declared), or the wrapper's definition `td.tabs = {` in library.js; an alias (`= desk.tabs`), a
  // bracket (`desk.tabs[…]`) or a bare use is a failure, since its member cannot be checked
  for (const src of pageJs) {
    const text = cleanSource(readFileSync(src, 'utf8'));
    for (const m of text.matchAll(/\b(desk|td)\.tabs(?![\w$])([^\n]{0,12})/g)) {
      const member = /^\.(\w+)/.exec(m[2])?.[1];
      const definition = m[1] === 'td' && /^\s*=\s*\{/.test(m[2]) && rel(src) === 'library.js';
      assert.ok(definition || (member && DESK_TABS.includes(member)), `${rel(src)}: "${m[0].trim()}" is not desk.tabs.<declared member>`);
    }
  }
});

test('desk.add takes its body as an array (desk.add spreads it); a single node is not iterable, so it fails loudly', () => {
  const w = win.desk.add({ id: 'probe', kind: 'panel', title: 'Probe', sizes: ['m'], widths: { m: 100 }, body: [document.createElement('div')] });
  assert.equal(w.body.children.length, 1, 'the body holds the one node');
  assert.throws(() => win.desk.add({ id: 'probe2', kind: 'panel', title: 'Probe', sizes: ['m'], widths: { m: 100 }, body: document.createElement('div') }),
    TypeError, 'a non-array body must not be accepted (browser elements are not iterable)');
});

test('desk windows (the desk\'s add): the members the window has', () => {
  for (const w of [win.collision, win.catcher.card.win]) sameSet('a desk window', DESK_WIN, membersOf(w).map((m) => m.split(':')[0]));
});

test('consumers: the members a module calls on a window it is handed are the window\'s members, and those are pinned', () => {
  for (const c of CONSUMERS) {
    // the window as the module receives it: its factory on a stub desk, so the page's desk is not changed by the test
    const handed = compareWindow({ add: () => ({ show() {} }) }, { send() {}, feed: win.feed });
    sameSet(`${c.window} (the window ${c.file} is handed)`, CONSUMER_WINDOWS[c.window], membersOf(handed));
    const names = membersOf(handed).map((m) => m.split(':')[0]);
    const text = cleanSource(readFileSync(new URL(`../web/control/${c.file}`, import.meta.url), 'utf8'));
    for (const m of text.matchAll(new RegExp(`(?<![\\w$.])${c.recv}\\.(\\w+)`, 'g'))) {
      assert.ok(names.includes(m[1]), `${c.file}: ${c.recv}.${m[1]} is not a member of the ${c.window} window`);
    }
  }
});

test('event listeners: the page registers exactly these event types (a misspelt type is a new one)', () => {
  sameSet('event types', EVENTS, [...new Set(LISTENED)].sort());
});
