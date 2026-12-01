// The Components menu's rows (web/control/library.js update) on tests/fake_dom.mjs: a row for a window this machine cannot use is
// hidden and shown again when it is offered; a row's wait pill shows its text while the window waits and hides when it does not;
// a row's pressed look (aria-pressed) and its .on class agree after a press and after the window is taken off or put on the desk;
// a row's title follows its window's (a re-added window's new title shows).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
const proto = Object.getPrototypeOf(document.createElement('div'));
proto.getBoundingClientRect ??= () => ({ left: 0, right: 0, top: 0, bottom: 0 });
document.addEventListener ??= () => {};
Object.assign(globalThis, { window: { innerWidth: 1280, addEventListener() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} } });
const { library, libraryMenu } = await import('../web/control/library.js');

const desk = { add: () => ({ show: () => {}, root: document.createElement('section') }) };
const rowOf = (m, label) => m.pop.querySelectorAll('button').find((b) => b.textContent === label);
const waitOf = (row) => row.querySelectorAll('span').find((s) => s.classList.contains('wait'));
const lit = (row) => [row.getAttribute('aria-pressed'), row.classList.contains('on')];

test('a row for a window this machine cannot use is hidden, and shown again when it is offered', () => {
  const td = library(desk);
  td.add({ id: 'pitcher', title: 'Pitcher' });
  td.add({ id: 'now', title: 'Now' });
  td.tabs.offer({ pitcher: true, now: true });
  const m = libraryMenu(td);
  m.fab.dispatch('click');
  const row = rowOf(m, 'Pitcher');
  assert.equal(row.hidden, false, 'offered: shown');
  td.tabs.offer({ pitcher: false });
  assert.equal(row.hidden, true, 'not usable here: hidden');
  assert.equal(rowOf(m, 'Now').hidden, false, 'the other rows stay');
  td.tabs.offer({ pitcher: true });
  assert.equal(row.hidden, false, 'offered again: shown again');
});

test('the wait pill shows its text while the window waits, and hides when the window does not wait', () => {
  const td = library(desk);
  const w = td.add({ id: 'calibrate', title: 'Calibrate' });
  td.tabs.offer({ calibrate: true });
  const m = libraryMenu(td);
  m.fab.dispatch('click');
  const row = rowOf(m, 'Calibrate');
  assert.equal(waitOf(row).hidden, true, 'no wait while the window shows');
  assert.equal(waitOf(row).textContent, '');
  w.show(false, 'Streaming or Move mode');
  assert.equal(waitOf(row).hidden, false, 'waiting: the pill shows');
  assert.equal(waitOf(row).textContent, 'waits: Streaming or Move mode');
  assert.equal(row.classList.contains('na'), true);
  w.show(true);
  assert.equal(waitOf(row).hidden, true, 'its panel wants it: the pill hides');
  assert.equal(row.classList.contains('na'), false);
});

test('a row\'s aria-pressed and its .on class agree: after a press, and when the window is taken off or put on the desk', () => {
  const td = library(desk);
  td.add({ id: 'now', title: 'Now' }); // on the desk by default
  td.add({ id: 'drives', title: 'Drives' }); // waits in the menu
  td.tabs.offer({ now: true, drives: true });
  const m = libraryMenu(td);
  m.fab.dispatch('click');
  const now = rowOf(m, 'Now'), drives = rowOf(m, 'Drives');
  assert.deepEqual(lit(now), ['true', true]);
  assert.deepEqual(lit(drives), ['false', false]);
  drives.dispatch('click');
  assert.deepEqual(lit(drives), ['true', true], 'pressed: on the desk, both say so');
  td.tabs.away('now', true);
  assert.deepEqual(lit(now), ['false', false], 'taken off the desk from elsewhere: both say so');
  td.tabs.away('now', false);
  assert.deepEqual(lit(now), ['true', true], 'put back: both say so');
});

test('a row\'s title follows its window: a re-added window\'s new title shows in its row', () => {
  const td = library(desk);
  td.add({ id: 'drives', title: 'Drives' });
  td.tabs.offer({ drives: true });
  const m = libraryMenu(td);
  m.fab.dispatch('click');
  assert.ok(rowOf(m, 'Drives'));
  td.add({ id: 'drives', title: 'Drives 2' });
  td.tabs.offer({ drives: true });
  assert.equal(rowOf(m, 'Drives'), undefined, 'the old title is gone');
  assert.ok(rowOf(m, 'Drives 2'), 'the row says the new one');
});
