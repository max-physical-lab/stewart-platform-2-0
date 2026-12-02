// The component library (web/control/library.js) and the ⌘K palette (web/control/palette.js), on tests/dom.mjs (happy-dom): a window shows
// while it is on the desk and its panel wants it; the palette lists the hello's verbs (not a list of its own), filters them, and
// moves to a verb's control only when the page has one (it never sends a verb).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './dom.mjs';

install();
const stored = new Map();
globalThis.localStorage = { getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v), removeItem: (k) => stored.delete(k) };
const { library, GROUPS, DEFAULT } = await import('../web/control/library.js');
const { palette, verbKey } = await import('../web/control/palette.js');

// a desk stand-in: add() returns {root, show(on)} and records what the desk shows
function fakeDesk() {
  const shown = new Map();
  const desk = { add: (o) => { const w = { root: {}, body: o.body, show: (on) => { shown.set(o.id, on); } }; shown.set(o.id, true); return w; },
    reset() {}, ready() {} };
  return { desk, shown };
}

test('a window shows while it is on the desk and its panel wants it; any group mix at once; the choice is remembered', () => {
  const { desk, shown } = fakeDesk();
  const td = library(desk);
  td.add({ id: 'now' }); td.add({ id: 'power' }); const cal = td.add({ id: 'calibrate' }); td.add({ id: 'drives' });
  assert.equal(shown.get('power'), true, 'a Control window is on a first desk');
  assert.equal(shown.get('now'), true, 'and Now, a Monitor one, with it');
  assert.equal(shown.get('drives'), false, 'the other Monitor windows wait in the menu');
  td.tabs.away('drives', false);
  td.tabs.away('calibrate', false);
  assert.equal(shown.get('drives'), true);
  assert.equal(shown.get('calibrate'), true, 'Control, Calibration and Monitor on the desk at once');
  cal.show(false, 'Streaming or Move');
  assert.equal(shown.get('calibrate'), false, 'its panel asked it off');
  assert.deepEqual(td.tabs.item('calibrate'), { title: 'calibrate', on: true, want: false, why: 'Streaming or Move' }, 'the menu says what it waits for');
  cal.show(true);
  td.tabs.away('power', true);
  assert.equal(shown.get('power'), false);
  assert.deepEqual(JSON.parse(stored.get('stewart.library')).sort(), [...DEFAULT.filter((id) => id !== 'power'), 'drives', 'calibrate'].sort());
  assert.ok(Object.values(GROUPS).flat().includes('calibrate') && Object.keys(GROUPS).join() === 'Control,Calibration,Monitor');
  td.add({ id: 'disturb', title: 'Disturb' });
  assert.equal(td.tabs.item('disturb').title, 'Disturb');
  td.tabs.offer({ disturb: false });
  assert.equal(td.tabs.item('disturb'), null, 'what this machine cannot use is not in the menu');
});

test('the palette lists the hello’s verbs, filters them, and moves to a control only where the page has one', () => {
  const verbs = [{ type: 'cal', action: 'status', lease: 'free', summary: 'the calibration file', cli: 'cal status' },
    { type: 'calrun', action: 'trim', lease: 'lease', summary: 'move one leg’s zero', cli: 'cal trim LEG DEG', widget: 'cal-trim-0+' },
    { type: 'mode', action: null, lease: 'lease', summary: 'the mode', cli: 'mode M' }];
  const ctrl = { scrolled: 0, focused: 0, scrollIntoView() { this.scrolled++; }, focus() { this.focused++; }, classList: { add() {} } };
  globalThis.document.querySelector = (sel) => (sel === '[data-verb="calrun.trim"]' ? ctrl : null); // the page has a control for calrun.trim only
  const p = palette({ verbs: () => verbs });
  p.open(true);
  assert.equal(p.isOpen(), true);
  const keys = () => [p.root, ...p.root.querySelectorAll("*")].filter((n) => n.getAttribute?.('data-verb')).map((n) => n.getAttribute('data-verb'));
  assert.deepEqual(keys(), ['cal.status', 'calrun.trim', 'mode']);
  assert.equal(verbKey({ type: 'mode', action: null }), 'mode');
  // a verb with no control here: the palette says so and the CLI line, and sends nothing
  const li = [p.root, ...p.root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-verb') === 'cal.status');
  li.dispatchEvent(new Event('click'));
  assert.match(p.root.textContent, /cal\.status: no control on this page · CLI: cal status/);
  assert.equal(p.isOpen(), true);
  // a verb with a control here: the palette closes and goes to it, and sends nothing
  p.open(true);
  [p.root, ...p.root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-verb') === 'calrun.trim').dispatchEvent(new Event('click'));
  assert.equal(ctrl.scrolled, 1);
  assert.equal(p.isOpen(), false);
});

test('the palette rows are kit buttons (the verb on the button), with no listbox or option role on the hand-made list', () => {
  const verbs = [{ type: 'cal', action: 'status', lease: 'free', summary: 'the calibration file', cli: 'cal status' }];
  const p = palette({ verbs: () => verbs });
  p.open(true);
  const all = [p.root, ...p.root.querySelectorAll("*")];
  assert.ok(all.every((n) => n.getAttribute?.('role') !== 'option' && n.getAttribute?.('role') !== 'listbox'), 'no option or listbox role: the rows are buttons');
  const row = all.find((n) => n.getAttribute?.('data-verb') === 'cal.status');
  assert.equal(row.tagName, 'BUTTON', 'the verb sits on the row button, the kit control that picks it');
  assert.equal(row.getAttribute('class').split(' ').includes('pal-row'), true, 'the row keeps the palette look class');
});
