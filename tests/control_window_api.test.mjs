// The control page's window API (Phase 0b: pinned, no behaviour). build() runs as the page runs it (control_window_api.mjs, main.js's
// own text and imports); what it builds, returns and calls is pinned in control_window_api_data.mjs: each window's members (SNAPSHOT),
// the returned API (API), each unit of build() with its calls in order (UNITS: its named functions, bus.add registrations, the
// returned object, and "build" for the rest), and the desk's allowlists. Every call of a unit must resolve to a function on the page's
// real objects. Any drift fails here: update the data in the same commit as the change (Phase 4 replaces it with defineWindow).
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import { FIRST, LINK } from './control_window_env.mjs';
import { buildPage, MAIN } from './control_window_api.mjs';
import { API, DESK, DESK_TABS, DESK_WIN, NOT_WINDOWS, SNAPSHOT, UNITS } from './control_window_api_data.mjs';
import { LOCAL_METHODS, unitsOf } from './control_window_reach.mjs';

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

test('SNAPSHOT: every object build() leaves in a top-level name, and the nested objects main.js reaches, with their members', () => {
  const objects = Object.keys(win).filter((k) => isWindow(win[k]) && !NOT_WINDOWS.includes(k));
  const nested = Object.keys(SNAPSHOT).filter((k) => k.includes('.'));
  assert.deepEqual(Object.keys(SNAPSHOT).filter((k) => !k.includes('.')).sort(), [...objects].sort(), 'the snapshot lists exactly the objects build() makes');
  for (const key of Object.keys(SNAPSHOT)) {
    assert.deepEqual(membersOf(at(key)), SNAPSHOT[key], `${key}: its members drifted from the snapshot`);
  }
  for (const key of nested) assert.ok(at(key) !== undefined, `${key}: nested path is gone`);
});

test('API: the object build() returns has the keys start.js calls, and only those', () => {
  const start = readFileSync(new URL('../web/control/start.js', import.meta.url), 'utf8');
  const used = new Set([...start.matchAll(/\bui\??\.(\w+)/g)].map((m) => m[1]));
  assert.deepEqual(Object.keys(page.api), API, 'the returned keys drifted (update API and start.js together)');
  assert.deepEqual([...used].sort(), [...API].sort(), 'start.js calls exactly the returned API');
  for (const k of API) assert.equal(typeof page.api[k], 'function', `api.${k} is a function`);
});

test('UNITS: build()\'s units are these, in this order (bus.add registrations in the order the page registers them)', () => {
  assert.deepEqual([...units.keys()], Object.keys(UNITS));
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
      if (LOCAL_METHODS.has(c.split('.').at(-1)) && c.includes('.')) continue; // array and string methods on local values
      assert.equal(typeof rootOf(c), 'function', `${name}: ${c} is not a function on the page (renamed, removed, or not exposed)`);
    }
  }
});

test('desk and desk.tabs: the members the page has are the members declared; no module reads desk.tabs.<other>', () => {
  const have = (o) => membersOf(o).map((m) => m.split(':')[0]);
  assert.deepEqual(have(win.desk).sort(), [...DESK].sort(), 'desk members drifted');
  assert.deepEqual(have(win.desk.tabs).sort(), [...DESK_TABS].sort(), 'desk.tabs members drifted');
  // desk.tabs is named the same in every module that holds the desk (a DOM element named desk, phone.js, is not the desk)
  const sources = [];
  const walk = (dir) => { for (const f of readdirSync(dir, { withFileTypes: true })) (f.isDirectory() ? walk(new URL(`${f.name}/`, dir)) : sources.push(new URL(f.name, dir))); };
  walk(new URL('../web/control/', import.meta.url));
  for (const src of sources.filter((u) => u.pathname.endsWith('.js'))) {
    for (const m of readFileSync(src, 'utf8').matchAll(/\bdesk\.tabs\.(\w+)/g)) {
      assert.ok(DESK_TABS.includes(m[1]), `${src.pathname.split('/web/control/')[1]}: desk.tabs.${m[1]} is not a member of desk.tabs`);
    }
  }
});

test('desk windows (the desk\'s add): the members the window has', () => {
  for (const w of [win.collision, win.catcher.card.win]) {
    assert.deepEqual(membersOf(w).map((m) => m.split(':')[0]).sort(), [...DESK_WIN].sort());
  }
});
