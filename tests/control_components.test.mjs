// The Components popover (web/control/library.js) and View ▾ (viewmenu.js) on happy-dom: the rows are the kit's toggles
// (aria-pressed; the popover is no menu), each group is a labelled group, the fab and phone triggers are disclosures (aria-expanded
// follows the popover), an activated row keeps its node and the focus (its state and title update in place), and Escape closes the
// popover and returns the focus to the trigger that opened it.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({ left: 0, right: 0, top: 0, bottom: 0 });
document.addEventListener ??= () => {};
Object.assign(globalThis, { window: { innerWidth: 1280, addEventListener() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} } });
const { library, libraryMenu } = await import('../web/control/library.js');
const { pressEscape } = await import('../web/control/pointer.js');

const desk = { add: () => ({ show: () => {}, root: document.createElement('section') }) };
function menu() {
  const td = library(desk);
  for (const id of ['power', 'now', 'time']) td.add({ id, title: id[0].toUpperCase() + id.slice(1), pinned: false, sizes: ['m'], widths: { m: 200 } });
  td.tabs.offer({ power: true, now: true, time: true });
  return { td, m: libraryMenu(td) };
}
const rowOf = (m, label) => m.pop.querySelectorAll('button').find((b) => b.textContent === label);

test('the popover is no menu: groups are labelled groups, rows are toggles (aria-pressed)', () => {
  const { m } = menu();
  m.fab.dispatchEvent(new Event('click'));
  assert.equal(m.pop.getAttribute('role'), null, 'no role=menu');
  const groups = m.pop.querySelectorAll('div').filter((d) => d.getAttribute('role') === 'group');
  assert.ok(groups.length >= 2);
  for (const g of groups) {
    const h = m.pop.querySelectorAll('h3').find((x) => x.getAttribute('id') === g.getAttribute('aria-labelledby'));
    assert.ok(h, 'aria-labelledby names a heading of its own group');
  }
  const row = rowOf(m, 'Time');
  assert.equal(row.getAttribute('aria-pressed'), 'true');
  assert.equal(row.getAttribute('role'), null, 'no menuitemcheckbox');
});

test('an activated row keeps its node and the focus; its pressed state follows in place', () => {
  const { m } = menu();
  m.fab.dispatchEvent(new Event('click'));
  const row = rowOf(m, 'Time');
  row.focus();
  row.dispatchEvent(new Event('click'));
  assert.equal(rowOf(m, 'Time'), row, 'the same node after a change');
  assert.equal(document.activeElement, row, 'focus stays on the row');
  assert.equal(row.getAttribute('aria-pressed'), 'false');
  row.dispatchEvent(new Event('click'));
  assert.equal(row.getAttribute('aria-pressed'), 'true');
});

test('the triggers are disclosures: aria-expanded follows the popover; Escape closes it and focuses the trigger', () => {
  const { m } = menu();
  assert.equal(m.fab.getAttribute('aria-expanded'), 'false');
  assert.equal(m.fab.getAttribute('aria-controls'), m.pop.getAttribute('id'));
  m.fab.dispatchEvent(new Event('click'));
  assert.equal(m.fab.getAttribute('aria-expanded'), 'true');
  assert.equal(m.pop.hidden, false);
  pressEscape();
  assert.equal(m.pop.hidden, true);
  assert.equal(m.fab.getAttribute('aria-expanded'), 'false');
  assert.equal(document.activeElement, m.fab, 'focus back on the trigger');
  m.phone.dispatchEvent(new Event('click'));
  assert.equal(m.phone.getAttribute('aria-expanded'), 'true');
  assert.equal(m.fab.getAttribute('aria-expanded'), 'false');
});
