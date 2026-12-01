// The fake DOM's fidelity (tests/fake_dom.mjs): the controls behave as a browser's do where the panels depend on it, so a test on the
// fake proves what the browser would do: a range's value is clamped to [min, max] and snapped to its step; a select selects its first
// option when none is picked, and an unknown value selects none; removing the hidden attribute shows the element again.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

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
