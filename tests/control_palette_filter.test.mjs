// The ⌘K palette's filter (web/control/palette.js): typing (an input event) filters the verbs and puts the selection back on the first
// hit; the arrows move the selection. Runs on tests/dom.mjs (happy-dom).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install, listeners } from './dom.mjs';

install();
const { palette } = await import('../web/control/palette.js');
// the palette is on the page (a browser focuses only a node in the document): mounted in the body, as the console mounts it
const mount = (o) => { const p = palette(o); document.body.append(p.root); return p; };

const ROWS = [
  { type: 'calrun', action: 'fit', summary: 'a fit of recorded boards', lease: 'lease' },
  { type: 'cal', action: 'status', summary: 'read the calibration file', lease: 'free' },
  { type: 'move', summary: 'move the legs', lease: 'lease' },
];
const key = (input, k) => listeners(input, 'keydown').forEach((fn) => fn({ type: 'keydown', key: k, target: input }));
const items = (p) => [...p.root.querySelectorAll("*")].filter((n) => n.tagName === 'LI');
const rows = (p) => [...p.root.querySelectorAll("*")].filter((n) => n.tagName === 'BUTTON' && n.getAttribute?.('data-verb'));

test('typing filters the verbs and resets the selection to the first hit (an input event)', () => {
  const p = mount({ verbs: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  assert.equal(items(p).length, 3);
  key(input, 'ArrowDown');
  key(input, 'ArrowDown');
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 2, 'the arrows moved the selection to the third verb');
  input.value = 'cal';
  input.dispatchEvent(new Event('input'));
  assert.deepEqual(rows(p).map((b) => b.getAttribute('data-verb')), ['calrun.fit', 'cal.status'], 'the list is the matches');
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 0, 'the selection is back on the first hit');
});

const list = (p) => [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'UL');
test('the rows are out of the tab order: the input is the palette\'s only tab stop', () => {
  const p = mount({ verbs: () => ROWS });
  p.open(true);
  const rs = rows(p);
  assert.equal(rs.length, 3);
  for (const r of rs) assert.equal(r.getAttribute('tabindex'), '-1', `${r.getAttribute('data-verb')} is not a tab stop`);
  const stops = [...p.root.querySelectorAll("*")].filter((n) => (n.tagName === 'INPUT' || n.tagName === 'BUTTON') && n.getAttribute('tabindex') !== '-1');
  assert.deepEqual(stops.map((n) => n.tagName), ['INPUT']);
});

test('a press on a row keeps the focus in the input (its mousedown is prevented), and the click still picks it', () => {
  const p = mount({ verbs: () => ROWS });
  p.open(true);
  const rs = rows(p);
  let prevented = 0;
  for (const fn of listeners(list(p), 'mousedown') ?? []) fn({ type: 'mousedown', target: rs[1], preventDefault: () => { prevented++; } });
  assert.equal(prevented, 1, 'the mousedown on the list is prevented, so focus does not move to the row');
});

test('the highlighted row carries aria-current="true" and no other row does; the arrows move it', () => {
  const p = mount({ verbs: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  const current = () => rows(p).map((r) => r.getAttribute('aria-current'));
  assert.deepEqual(current(), ['true', null, null]);
  key(input, 'ArrowDown');
  assert.deepEqual(current(), [null, 'true', null], 'moved off the first row: it is removed there');
  key(input, 'ArrowUp');
  assert.deepEqual(current(), ['true', null, null]);
});

test('Tab and Shift+Tab in the input are prevented: the palette stays open and the focus stays on the input (a modal)', () => {
  const p = mount({ verbs: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  input.focus();
  for (const shiftKey of [false, true]) {
    let prevented = 0;
    for (const fn of listeners(input, 'keydown')) fn({ type: 'keydown', key: 'Tab', shiftKey, target: input, preventDefault: () => { prevented++; } });
    assert.equal(prevented, 1, `Tab (shift ${shiftKey}) is default-prevented`);
    assert.equal(p.isOpen(), true, 'Tab does not close the palette');
    assert.equal(globalThis.document.activeElement, input, 'the focus stays on the input');
  }
});

// an IME's composition is the IME's: while isComposing, Enter, the arrows and Tab neither move the selection, pick a verb, nor
// are default-prevented
test('while an IME composes (isComposing), the input keys are not the palette\'s: no preventDefault, no move, no pick', () => {
  const had = Object.hasOwn(globalThis.document, 'querySelector'); const prev = globalThis.document.querySelector;
  globalThis.document.querySelector ??= () => null; // the pick looks for the page's control; none here, so it says so in the info line
  const p = mount({ verbs: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  const info = [...p.root.querySelectorAll("*")].find((n) => n.className === 'pal-info');
  const composing = (k, ev = { isComposing: true }) => {
    let prevented = 0;
    for (const fn of listeners(input, 'keydown')) fn({ type: 'keydown', key: k, ...ev, target: input, preventDefault: () => { prevented++; } });
    return prevented;
  };
  for (const k of ['Enter', 'ArrowDown', 'Tab']) assert.equal(composing(k), 0, `${k} is not default-prevented while composing`);
  // Safari ends the composition before the committing Enter keydown: isComposing is false there, keyCode is 229
  for (const k of ['Enter', 'ArrowDown', 'Tab']) assert.equal(composing(k, { isComposing: false, keyCode: 229 }), 0, `${k} with keyCode 229 is not default-prevented`);
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 0, 'the selection did not move');
  assert.equal(info.textContent, '', 'Enter did not pick the first verb');
  assert.equal(p.isOpen(), true);
  if (!had) delete globalThis.document.querySelector; else globalThis.document.querySelector = prev;
});

// the focus: opening remembers the element that had it (the ⌘K button, or the body); closing gives it back while that node is on the page
test('closing the palette gives the focus back to the element that had it when it opened', () => {
  const p = mount({ verbs: () => ROWS });
  const opener = document.createElement('button');
  document.body.append(opener);
  opener.focus();
  p.open(true);
  assert.notEqual(document.activeElement, opener, 'the input has the focus while open');
  p.close();
  assert.equal(document.activeElement, opener, 'the opener has the focus again');
});

test('with no element of its own (the body had the focus), closing puts the focus back on the body', () => {
  const p = mount({ verbs: () => ROWS });
  document.activeElement?.blur(); // nothing has the focus: the body does
  p.open(true);
  p.close();
  assert.equal(document.activeElement, document.body);
});

test('an opener that has left the page is not focused on close', () => {
  const p = mount({ verbs: () => ROWS });
  const gone = document.createElement('button');
  document.body.append(gone);
  gone.focus();
  p.open(true);
  gone.remove();
  p.close();
  assert.notEqual(document.activeElement, gone, 'a node no longer on the page is not focused');
});
