// The control page's windows' API as it is now (Phase 0b, a snapshot). Each factory main.js build() uses is built on stubs
// (control_window_api.mjs) and its returned members are compared with the snapshot in control_window_api_data.mjs; the matrix of
// capabilities is derived from that; and main.js's lock() and bus.add() reaches are checked line by line against the source.
// Any drift fails here: update the data consciously, in the same commit as the change (Phase 4 replaces it with defineWindow).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { buildWindows } from './control_window_api.mjs';
import { MAIN_BUS, MAIN_LOCK, MAIN_SETMODE, SNAPSHOT } from './control_window_api_data.mjs';

const built = buildWindows();
const MAIN = readFileSync(new URL('../web/control/main.js', import.meta.url), 'utf8').split('\n');
const kind = (v) => (typeof v === 'function' ? 'function' : v !== null && typeof v === 'object' ? 'object' : 'value');
const membersOf = (o) => Object.keys(o).filter((m) => m !== 'then').sort().map((m) => `${m}:${kind(o[m])}`);
// a snapshot key is a top-level window, or "window.member" for a nested object main.js reaches
const resolve = (win, path) => path.split('.').reduce((o, k) => o?.[k], built[win]);

// the capability matrix: which of the members each window has, derived from a members table
const CAPS = ['hello', 'frame', 'gate', 'lock', 'refused', 'failed', 'cancel', 'show', 'configure', 'reset', 'status', 'retitle'];
const matrixOf = (table) => Object.fromEntries(Object.entries(table).map(([w, ms]) => {
  const names = ms.map((m) => m.split(':')[0]);
  return [w, Object.fromEntries(CAPS.map((c) => [c, names.includes(c)]))];
}));

test('every factory main.js build() uses returns the members the snapshot records (name and kind)', () => {
  const top = Object.keys(SNAPSHOT).filter((k) => !k.includes('.'));
  assert.deepEqual(top.sort(), Object.keys(built).sort(), 'the snapshot lists exactly the windows the builder makes');
  for (const key of Object.keys(SNAPSHOT)) {
    const obj = key.includes('.') ? key.split('.').reduce((o, k) => o?.[k], built) : built[key];
    assert.deepEqual(membersOf(obj), SNAPSHOT[key], `${key}: its members drifted from the snapshot`);
  }
});

test('the capability matrix, derived from the built windows, equals the one derived from the snapshot', () => {
  const fromBuilt = Object.fromEntries(Object.keys(built).map((w) => [w, membersOf(built[w])]));
  const fromSnap = Object.fromEntries(Object.keys(built).map((w) => [w, SNAPSHOT[w]]));
  assert.deepEqual(matrixOf(fromSnap), matrixOf(fromBuilt));
  // the matrix is not empty where it must not be: every window with a hello or a frame says so
  const m = matrixOf(fromSnap);
  assert.equal(m.powerCard.gate, true, 'powerCard gates its controls (the gate) and has hello and frame');
  assert.equal(m.powerCard.hello && m.powerCard.frame, true);
});

const lineOf = (e) => (e.file ? readFileSync(new URL(`../web/control/${e.file}`, import.meta.url), 'utf8').split('\n') : MAIN)[e.line - 1];

test('main.js lock(): each cited line still makes the call the table says, and the method reached exists', () => {
  for (const e of MAIN_LOCK) {
    assert.ok(MAIN[e.line - 1]?.includes(e.text), `main.js:${e.line} no longer has "${e.text}" (update MAIN_LOCK)`);
    assert.equal(typeof resolve(e.win, e.path), 'function', `${e.win}.${e.path} is not a function`);
  }
});

test('main.js bus.add(): each registration and each call it makes is where the table says', () => {
  for (const reg of MAIN_BUS) {
    assert.ok(MAIN[reg.line - 1]?.includes(`bus.add('${reg.reg}'`), `main.js:${reg.line} is no longer bus.add('${reg.reg}') (update MAIN_BUS)`);
    for (const stage of ['hello', 'frame']) {
      for (const c of reg[stage] ?? []) {
        assert.ok(lineOf(c)?.includes(c.text), `${c.file ?? 'main.js'}:${c.line} no longer has "${c.text}" (${reg.reg}.${stage})`);
        if (c.win && c.win !== 'chain') assert.equal(typeof resolve(c.win, c.path), 'function', `${c.win}.${c.path}`);
      }
    }
  }
});

test('main.js setMode(): each cited call is still made on the window the table names', () => {
  for (const e of MAIN_SETMODE) {
    assert.ok(MAIN[e.line - 1]?.includes(e.text), `main.js:${e.line} no longer has "${e.text}" (update MAIN_SETMODE)`);
    if (e.win) assert.equal(typeof resolve(e.win, e.path), 'function', `${e.win}.${e.path}`);
  }
});
