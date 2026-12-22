// The Components menu's rows (web/control/library.js update) on tests/dom.mjs (happy-dom): a row for a window this machine cannot use is
// hidden and shown again when it is offered; a row's wait pill shows its text while the window waits and hides when it does not;
// a row's pressed look is its aria-pressed alone (no .on class: the kit's state, the CSS keys on it), after a press and after the window is taken off or put on the desk;
// a row's title follows its window's (a re-added window's new title shows).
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

const desk = { add: () => ({ show: () => {}, root: document.createElement('section') }) };
const rowOf = (m, label) => m.pop.querySelectorAll('button').find((b) => b.textContent === label);
const waitOf = (row) => row.querySelectorAll('span').find((s) => s.classList.contains('wait'));
const lit = (row) => row.getAttribute('aria-pressed');

test('a saved crank window does not displace the platform selection or pinned Power', (t) => {
  t.mock.method(localStorage, 'getItem', (key) => key === 'stewart.library' ? JSON.stringify(['legs', 'fan']) : null);
  const td = library(desk);
  td.add({ id: 'power', pinned: true });
  td.add({ id: 'fan' });
  td.add({ id: 'target' });
  assert.equal(td.tabs.item('legs'), null);
  assert.equal(td.tabs.isShown('fan'), true);
  assert.equal(td.tabs.isShown('target'), false);
  assert.equal(td.tabs.isShown('power'), true);
});

test('a row for a window this machine cannot use is hidden, and shown again when it is offered', () => {
  const td = library(desk);
  td.add({ id: 'pitcher', title: 'Pitcher' });
  td.add({ id: 'time', title: 'Time' });
  td.tabs.offer({ pitcher: true, time: true });
  const m = libraryMenu(td);
  m.fab.dispatchEvent(new Event('click'));
  const row = rowOf(m, 'Pitcher');
  assert.equal(row.hidden, false, 'offered: shown');
  td.tabs.offer({ pitcher: false });
  assert.equal(row.hidden, true, 'not usable here: hidden');
  assert.equal(rowOf(m, 'Time').hidden, false, 'the other rows stay');
  td.tabs.offer({ pitcher: true });
  assert.equal(row.hidden, false, 'offered again: shown again');
});

test('the wait pill shows its text while the window waits, and hides when the window does not wait', () => {
  const td = library(desk);
  const w = td.add({ id: 'drives', title: 'Drives' });
  td.tabs.offer({ drives: true });
  const m = libraryMenu(td);
  m.fab.dispatchEvent(new Event('click'));
  const row = rowOf(m, 'Drives');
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

test('a row\'s aria-pressed is its look (no .on class): after a press, and when the window is taken off or put on the desk', () => {
  const td = library(desk);
  td.add({ id: 'time', title: 'Time' }); // on the desk by default
  td.add({ id: 'drives', title: 'Drives' }); // waits in the menu
  td.tabs.offer({ time: true, drives: true });
  const m = libraryMenu(td);
  m.fab.dispatchEvent(new Event('click'));
  const time = rowOf(m, 'Time'), drives = rowOf(m, 'Drives');
  assert.equal(lit(time), 'true');
  assert.equal(lit(drives), 'false');
  drives.dispatchEvent(new Event('click'));
  assert.equal(lit(drives), 'true', 'pressed: on the desk, aria-pressed says so');
  td.tabs.away('time', true);
  assert.equal(lit(time), 'false', 'taken off the desk from elsewhere: aria-pressed says so');
  td.tabs.away('time', false);
  assert.equal(lit(time), 'true', 'put back: aria-pressed says so');
});

test('a row\'s title follows its window: a re-added window\'s new title shows in its row', () => {
  const td = library(desk);
  td.add({ id: 'drives', title: 'Drives' });
  td.tabs.offer({ drives: true });
  const m = libraryMenu(td);
  m.fab.dispatchEvent(new Event('click'));
  assert.ok(rowOf(m, 'Drives'));
  td.add({ id: 'drives', title: 'Drives 2' });
  td.tabs.offer({ drives: true });
  assert.equal(rowOf(m, 'Drives'), undefined, 'the old title is gone');
  assert.ok(rowOf(m, 'Drives 2'), 'the row says the new one');
});

// Machine is pinned: it cannot be taken off the desk (no ×, no away()), and a window that is closed is not shown (tabs.isShown)
test('Machine is pinned: taken off the desk it stays on; a closed window is not shown; a shown one is', () => {
  const td = library(desk);
  td.add({ id: 'power', title: 'Machine', pinned: true });
  td.add({ id: 'target', title: 'Target' });
  td.tabs.away('power', true);
  assert.equal(td.tabs.isAway('power'), false, 'Machine cannot be closed');
  assert.equal(td.tabs.isShown('power'), true, 'on the desk and wanted: shown');
  td.tabs.away('target', true);
  assert.equal(td.tabs.isAway('target'), true, 'Target closes');
  assert.equal(td.tabs.isShown('target'), false, 'a closed window is not shown');
});
