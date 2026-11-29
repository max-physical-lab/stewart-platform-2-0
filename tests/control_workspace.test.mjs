// U7's workspace tabs (web/control/tabs.js) and the ⌘K palette (web/control/palette.js), on tests/fake_dom.mjs: a tab shows its group and
// hides the rest without undoing a panel's own choice; the palette lists the hello's verbs (not a list of its own), filters them, and
// moves to a verb's control only when the page has one (it never sends a verb).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { tabbed, tabBar, GROUPS } = await import('../web/control/tabs.js');
const { palette, verbKey } = await import('../web/control/palette.js');

// a desk stand-in: add() returns {root, show(on)} and records what the desk shows
function fakeDesk() {
  const shown = new Map();
  const desk = { add: (o) => { const w = { root: {}, body: o.body, show: (on) => { shown.set(o.id, on); } }; shown.set(o.id, true); return w; },
    reset() {}, ready() {} };
  return { desk, shown };
}

test('a tab shows its group and hides the others; a panel’s own choice survives a tab change', () => {
  const { desk, shown } = fakeDesk();
  const td = tabbed(desk);
  td.add({ id: 'now' }); td.add({ id: 'power' }); const cal = td.add({ id: 'calibrate' }); td.add({ id: 'legs' });
  assert.equal(td.tabs.get(), 'Control');
  assert.equal(shown.get('now'), false, 'a Monitor window is hidden on the Control tab');
  assert.equal(shown.get('power'), true);
  td.tabs.set('Monitor');
  assert.equal(shown.get('now'), true);
  assert.equal(shown.get('power'), false);
  assert.equal(shown.get('calibrate'), false);
  // a panel that wants a window off keeps it off when its tab comes back
  td.tabs.set('Control');
  cal.show(true);
  assert.equal(shown.get('calibrate'), false, 'a Calibrate window never shows on another tab');
  td.tabs.set('Calibrate');
  assert.equal(shown.get('calibrate'), true);
  cal.show(false);
  td.tabs.set('Control');
  td.tabs.set('Calibrate');
  assert.equal(shown.get('calibrate'), false, 'the panel asked it off: it stays off');
});

test('a window in no group follows its panel; every group name is a tab; the tab bar marks the active one', () => {
  const { desk, shown } = fakeDesk();
  const td = tabbed(desk);
  const x = td.add({ id: 'unlisted' });
  td.tabs.set('Monitor');
  assert.equal(shown.get('unlisted'), true);
  x.show(false);
  assert.equal(shown.get('unlisted'), false);
  assert.deepEqual(td.tabs.names, Object.keys(GROUPS));
  const bar = tabBar(td);
  const sel = bar.buttons.find((b) => b.getAttribute('data-tab') === 'Monitor');
  td.tabs.set('Monitor');
  assert.equal(sel.getAttribute('aria-selected'), 'true');
  assert.equal(bar.buttons.find((b) => b.getAttribute('data-tab') === 'Control').getAttribute('aria-selected'), 'false');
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
  const keys = () => [p.root, ...p.root.all()].filter((n) => n.attrs?.['data-verb']).map((n) => n.attrs['data-verb']);
  assert.deepEqual(keys(), ['cal.status', 'calrun.trim', 'mode']);
  assert.equal(verbKey({ type: 'mode', action: null }), 'mode');
  // a verb with no control here: the palette says so and the CLI line, and sends nothing
  const li = [p.root, ...p.root.all()].find((n) => n.attrs?.['data-verb'] === 'cal.status');
  li.dispatch('click');
  assert.match(p.root.textContent, /cal\.status: no control on this page · CLI: cal status/);
  assert.equal(p.isOpen(), true);
  // a verb with a control here: the palette closes and goes to it, and sends nothing
  p.open(true);
  [p.root, ...p.root.all()].find((n) => n.attrs?.['data-verb'] === 'calrun.trim').dispatch('click');
  assert.equal(ctrl.scrolled, 1);
  assert.equal(p.isOpen(), false);
});
