// The drives panel's meter (web/control/panels/drives.js): a non-finite fraction is an empty fill and the dash, never NaN%.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { meter } = await import('../web/control/panels/drives.js');

test('the drives meter: a non-finite fraction is a 0% fill and the dash in its value cell', () => {
  for (const f of [NaN, Infinity, -Infinity]) {
    const m = meter('D1', 0.8);
    m.set(f, '12 %', false);
    const fill = m.root.children[1].children[0];
    assert.equal(fill.style.width, '0%', `${f}: width`);
    assert.equal(m.root.children[2].textContent, '–', `${f}: the dash, not the text`);
  }
});

test('the drives meter: a finite fraction is its width and its text', () => {
  const m = meter('D1', 0.8);
  m.set(0.25, '12 %', false);
  assert.equal(m.root.children[1].children[0].style.width, '25%');
  assert.equal(m.root.children[2].textContent, '12 %');
});
