// The DOM the page's tests run on (tests/dom.mjs, happy-dom): the behaviours the panels depend on, as a browser has them. These were the
// fake DOM's fidelity checks; happy-dom keeps each of them, so they now pin the engine the tests use.
// fake proves what the browser would do: a range's value is clamped to [min, max] and snapped to its step; a select selects its first
// option when none is picked, and an unknown value selects none; removing the hidden attribute shows the element again.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install, listeners } from 'hwc/test-dom.mjs';

install();
const make = (tag, attrs = {}) => { const n = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v)); return n; };

test('a range clamps its value to [min, max] when it is read', () => {
  const r = make('input', { type: 'range', min: 0, max: 10, step: 'any', value: 5 });
  r.value = '12';
  assert.equal(r.value, '10');
  r.value = '-3';
  assert.equal(r.value, '0');
  r.value = '3.7';
  assert.equal(r.value, '3.7', 'step any: no snap');
});

test('a range snaps its value to the step from min, when step is a number (absent: 1)', () => {
  const r = make('input', { type: 'range', min: 0, max: 10, step: 1 });
  r.value = '3.7';
  assert.equal(r.value, '4');
  const s = make('input', { type: 'range', min: -80.75, max: 60, step: 0.5 });
  s.value = '10';
  assert.equal(s.value, '10.25', 'the grid is min + k·step, not multiples of step');
  const d = make('input', { type: 'range', min: 0, max: 10 });
  d.value = '2.6';
  assert.equal(d.value, '3', 'absent step is 1');
});

test('the attributes may come in any order: a range reads its clamp from its min and max as they are now', () => {
  const r = make('input', { type: 'range', value: 50 });
  r.setAttribute('min', '0');
  r.setAttribute('max', '20');
  assert.equal(r.value, '20');
});

test('a fresh select with options has its first option selected; with none, selectedIndex is -1', () => {
  const s = make('select');
  assert.equal(s.selectedIndex, -1);
  s.append(make('option', { value: 'a' }), make('option', { value: 'b' }));
  assert.equal(s.selectedIndex, 0);
  assert.equal(s.value, 'a');
});

test('a select set to a value it does not list selects none: value is empty and selectedIndex -1', () => {
  const s = make('select');
  s.append(make('option', { value: 'a' }), make('option', { value: 'b' }));
  s.value = 'b';
  assert.equal(s.selectedIndex, 1);
  s.value = 'nope';
  assert.equal(s.value, '');
  assert.equal(s.selectedIndex, -1);
});

test('removeAttribute("hidden") clears .hidden', () => {
  const n = make('div', { hidden: '' });
  assert.equal(n.hidden, true);
  n.removeAttribute('hidden');
  assert.equal(n.hidden, false);
  assert.equal(n.getAttribute('hidden'), null);
});

test('options appended to a select with no selection select its first option, as a browser does on insertion', () => {
  const s = make('select');
  s.append(make('option', { value: 'a' }));
  s.value = 'nope'; // none picked
  assert.equal(s.selectedIndex, -1);
  s.append(make('option', { value: 'b' }));
  assert.equal(s.selectedIndex, 0);
  assert.equal(s.value, 'a');
});

// The fake's focus and tree rules as a browser keeps them: insertBefore with a reference that is not a child throws (NotFoundError)
// and moves nothing; a node leaving the page (remove, removeChild, a move, replaceChildren, textContent) takes the focus with it when it
// holds it or a node below it, and the focus is then the body's; focus() does nothing on a hidden node (or below a hidden one) or a
// natively disabled one, while an aria-disabled button stays focusable (the kit's lock).
test('insertBefore with a reference that is not a child throws and moves nothing; a null reference appends', () => {
  const p = make('div'), a = make('span'), b = make('span'), stray = make('span'), n = make('i');
  p.append(a, b);
  assert.throws(() => p.insertBefore(n, stray), /not a child of this node/); // happy-dom's message (its DOMException carries no NotFoundError name)
  assert.deepEqual(p.children, [a, b], 'nothing moved');
  assert.equal(n.parentNode, null, 'the node was not taken');
  p.insertBefore(n, null);
  assert.deepEqual(p.children, [a, b, n], 'null: appended');
  const em = make('em');
  p.insertBefore(em, b);
  assert.equal(p.children[1], em, 'a child reference: before it');
});

// focus needs a node on the page (a browser focuses only a connected node): every tree here hangs off the body
test('a node that leaves the page takes the focus with it: the body has it then', () => {
  const outer = make('div'), p = make('div'), b = make('button');
  document.body.append(outer);
  outer.append(p);
  p.append(b);
  b.focus();
  assert.equal(document.activeElement, b);
  p.removeChild(b);
  assert.equal(document.activeElement, document.body, 'removed: the focus left it');

  const c = make('button');
  p.append(c);
  c.focus();
  outer.removeChild(p); // a node holding the focus below it leaves with it
  assert.equal(document.activeElement, document.body);

  const d = make('button');
  p.append(d);
  outer.append(p);
  d.focus();
  d.remove();
  assert.equal(document.activeElement, document.body);
  const e = make('button');
  p.append(e);
  e.focus();
  p.textContent = 'gone';
  assert.equal(document.activeElement, document.body, 'textContent drops the children');
});

test('focus() does nothing on a hidden node (or one below a hidden node) or a natively disabled one; aria-disabled stays focusable', () => {
  const hidden = make('button', { hidden: '' });
  document.body.append(hidden);
  hidden.focus();
  assert.equal(document.activeElement, document.body, 'hidden: not focused');
  const parent = make('div', { hidden: '' }), inner = make('button');
  document.body.append(parent);
  parent.append(inner);
  inner.focus();
  assert.equal(document.activeElement, document.body, 'below a hidden node: not focused');
  const off = make('button');
  off.disabled = true;
  document.body.append(off);
  off.focus();
  assert.equal(document.activeElement, document.body, 'natively disabled: not focused');
  const locked = make('button');
  locked.setAttribute('aria-disabled', 'true');
  document.body.append(locked);
  locked.focus();
  assert.equal(document.activeElement, locked, 'aria-disabled: still focusable (the kit\'s lock)');
});

test('textContent = null (and undefined) empties the node, as a browser does: no "null" text node', () => {
  const n = document.createElement('span');
  n.textContent = 'x';
  n.textContent = null;
  assert.equal(n.textContent, '');
  assert.equal(n.childNodes.length, 0, 'no text node at all');
  n.textContent = 'y';
  n.textContent = undefined;
  assert.equal(n.textContent, '', 'a nullable DOMString: undefined is null');
});

test('lastChild is the last child node, null when none', () => {
  const p = document.createElement('div');
  assert.equal(p.lastChild, null);
  const a = document.createElement('i');
  p.append(a, 'tail');
  assert.equal(p.lastChild.textContent, 'tail');
});

test('a listener that throws makes dispatchEvent throw (errorCapture disabled: a failing handler fails the test, as a browser call would)', () => {
  const b = make('button');
  document.body.append(b);
  b.addEventListener('click', () => { throw new Error('handler boom'); });
  assert.throws(() => b.dispatchEvent(new Event('click')), /handler boom/);
});

test('removeEventListener drops the listener from the record: a removed handler is no longer registered', () => {
  const b = make('button');
  const fn = () => {};
  b.addEventListener('click', fn);
  assert.equal(listeners(b, 'click').length, 1);
  b.removeEventListener('click', fn);
  assert.equal(listeners(b, 'click').length, 0, 'the removed listener is gone from the record');
});
