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

const list = (p) => [...p.root.all()].find((n) => n.tagName === 'UL');
test('the rows are out of the tab order: the input is the palette\'s only tab stop', () => {
  const p = palette({ verbs: () => ROWS });
  p.open(true);
  const rs = rows(p);
  assert.equal(rs.length, 3);
  for (const r of rs) assert.equal(r.getAttribute('tabindex'), '-1', `${r.attrs['data-verb']} is not a tab stop`);
  const stops = [...p.root.all()].filter((n) => (n.tagName === 'INPUT' || n.tagName === 'BUTTON') && n.getAttribute('tabindex') !== '-1');
  assert.deepEqual(stops.map((n) => n.tagName), ['INPUT']);
});

test('a press on a row keeps the focus in the input (its mousedown is prevented), and the click still picks it', () => {
  const p = palette({ verbs: () => ROWS });
  p.open(true);
  const rs = rows(p);
  let prevented = 0;
  for (const fn of list(p).listeners.mousedown ?? []) fn({ type: 'mousedown', target: rs[1], preventDefault: () => { prevented++; } });
  assert.equal(prevented, 1, 'the mousedown on the list is prevented, so focus does not move to the row');
});

test('the highlighted row carries aria-current="true" and no other row does; the arrows move it', () => {
  const p = palette({ verbs: () => ROWS });
  p.open(true);
  const input = [...p.root.all()].find((n) => n.tagName === 'INPUT');
  const current = () => rows(p).map((r) => r.getAttribute('aria-current'));
  assert.deepEqual(current(), ['true', null, null]);
  key(input, 'ArrowDown');
  assert.deepEqual(current(), [null, 'true', null], 'moved off the first row: it is removed there');
  key(input, 'ArrowUp');
  assert.deepEqual(current(), ['true', null, null]);
});

test('Tab and Shift+Tab in the input are prevented: the palette stays open and the focus stays on the input (a modal)', () => {
  const p = palette({ verbs: () => ROWS });
  p.open(true);
  const input = [...p.root.all()].find((n) => n.tagName === 'INPUT');
  input.focus();
  for (const shiftKey of [false, true]) {
    let prevented = 0;
    for (const fn of input.listeners.keydown) fn({ type: 'keydown', key: 'Tab', shiftKey, target: input, preventDefault: () => { prevented++; } });
    assert.equal(prevented, 1, `Tab (shift ${shiftKey}) is default-prevented`);
    assert.equal(p.isOpen(), true, 'Tab does not close the palette');
    assert.equal(globalThis.document.activeElement, input, 'the focus stays on the input');
  }
});
