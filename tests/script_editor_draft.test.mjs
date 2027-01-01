// The routines page's form outlives a load of the page (web/control/script/editor.js): a deploy loads every open page again (web/shared/fresh.js), and
// what was typed there comes back; a form kept by a build with other values starts at this build's defaults instead of failing the page.
import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';

const kept = new Map();
globalThis.localStorage = /** @type {any} */ ({ getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: (k) => kept.delete(k) });
install();
useVerbRows();
const { createGate, openFacts } = await import('hwc/control/gate/gate.js');
const { makeEditor } = await import('hwc/control/script/editor.js');

const num = (key, dflt) => ({ key, kind: 'float', unit: 's', doc: key, default: dflt, min: 0, max: 100, step: 1 });
const table = { key: 'points', kind: 'table', unit: '', doc: 'points', columns: [{ key: 't', kind: 'float', unit: 's', doc: 't', default: 1, min: 0, max: 9, step: 1 }], default: [{ t: 1 }], min_rows: 1, max_rows: 5 };
const GENS = [{ name: 'sweep', doc: 'a sweep', params: [num('secs', 5)] }, { name: 'steps', doc: 'steps', params: [num('secs', 7), table] }];

function open() {
  const asked = [];
  const editor = makeEditor({ draft: 'sp2.routine.draft', generators: GENS, say: { set() {} }, send: () => true,
    plan: { state: { phase: 'idle', shown: null }, edit: (gen, values) => asked.push([gen, values]) },
    gate: createGate(openFacts(() => ({ up: true, row: () => null }))) });
  return { editor, asked };
}

test('what was on the form is on it again after a load of the page', () => {
  kept.clear();
  open().editor.load({ name: 'mine', recipe: { gen: 'steps', params: { secs: 42, points: [{ t: 3 }, { t: 4 }] } } });
  const again = open();
  again.editor.ask();
  assert.deepEqual(again.asked, [['steps', { secs: 42, points: [{ t: 3 }, { t: 4 }] }]]);
  assert.equal(JSON.parse(kept.get('sp2.routine.draft')).name, 'mine-2');
});

test('a kept form this build cannot take: its defaults; a kept motion it does not have: the first one', () => {
  kept.set('sp2.routine.draft', JSON.stringify({ gen: 'steps', values: { secs: 42, points: 7 } }));
  const a = open();
  a.editor.ask();
  assert.equal(a.asked[0][1].points.length, 1);
  kept.set('sp2.routine.draft', JSON.stringify({ gen: 'gone', values: {} }));
  const b = open();
  b.editor.ask();
  assert.deepEqual(b.asked, [['sweep', { secs: 5 }]]);
});
