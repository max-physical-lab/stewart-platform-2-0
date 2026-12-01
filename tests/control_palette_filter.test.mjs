// The ⌘K palette's filter (web/control/palette.js): typing (an input event) filters the verbs and puts the selection back on the first
// hit; the arrows move the selection. Runs on tests/fake_dom.mjs.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { palette } = await import('../web/control/palette.js');

const ROWS = [
  { type: 'calrun', action: 'fit', summary: 'a fit of recorded boards', lease: 'lease' },
  { type: 'cal', action: 'status', summary: 'read the calibration file', lease: 'free' },
  { type: 'move', summary: 'move the legs', lease: 'lease' },
];
const key = (input, k) => input.listeners.keydown.forEach((fn) => fn({ type: 'keydown', key: k, target: input }));
const items = (p) => [...p.root.all()].filter((n) => n.tagName === 'LI');
const rows = (p) => [...p.root.all()].filter((n) => n.tagName === 'BUTTON' && n.attrs?.['data-verb']);

test('typing filters the verbs and resets the selection to the first hit (an input event)', () => {
  const p = palette({ verbs: () => ROWS });
  p.open(true);
  const input = [...p.root.all()].find((n) => n.tagName === 'INPUT');
  assert.equal(items(p).length, 3);
  key(input, 'ArrowDown');
  key(input, 'ArrowDown');
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 2, 'the arrows moved the selection to the third verb');
  input.value = 'cal';
  input.dispatch('input');
  assert.deepEqual(rows(p).map((b) => b.attrs['data-verb']), ['calrun.fit', 'cal.status'], 'the list is the matches');
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 0, 'the selection is back on the first hit');
});
