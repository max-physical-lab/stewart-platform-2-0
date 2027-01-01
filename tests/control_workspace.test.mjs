// The component library (web/control/library.js) and the ⌘K palette (web/control/palette.js), on tests/dom.mjs (happy-dom): a window shows
// while it is on the desk and its panel wants it; the palette lists the page's controls by their words and their window, filters them, and
// moves to one. It takes no sender, so it never sends a command.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { shownDesk } from './control_fakes.mjs';

install();
const stored = new Map();
globalThis.localStorage = { getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v), removeItem: (k) => stored.delete(k) };
const { library } = await import('hwc/control/library.js');
const { registry } = await import('../web/control/plan.js');
const GROUPS = registry.groupsOf(); // the menu's groups, from this machine's registry (plan.js)
const DEFAULT = registry.defaultOf(); // a first visit's desk
const { palette } = await import('../web/control/palette.js');

// a desk stand-in: add() returns {root, show(on)} and records what the desk shows

test('a window shows while it is on the desk and its panel wants it; any group mix at once; the choice is remembered', () => {
  const { desk, shown } = shownDesk();
  const td = library(desk, { registry, key: 'stewart.library' });
  td.add({ id: 'time' }); td.add({ id: 'power' }); const cam = td.add({ id: 'camera' }); td.add({ id: 'drives' });
  assert.equal(shown.get('power'), true, 'a Control window is on a first desk');
  assert.equal(shown.get('time'), true, 'and Time, a Monitor one, with it');
  assert.equal(shown.get('drives'), false, 'the other Monitor windows wait in the menu');
  td.tabs.away('drives', false);
  td.tabs.away('camera', false);
  assert.equal(shown.get('drives'), true);
  assert.equal(shown.get('camera'), true, 'Control and Monitor on the desk at once');
  cam.show(false, 'Streaming or Move');
  assert.equal(shown.get('camera'), false, 'its panel asked it off');
  assert.deepEqual(td.tabs.item('camera'), { title: 'camera', on: true, want: false, why: 'Streaming or Move' }, 'the menu says what it waits for');
  cam.show(true);
  td.tabs.away('power', true);
  assert.equal(shown.get('power'), false);
  assert.deepEqual(JSON.parse(stored.get('stewart.library')).sort(), [...DEFAULT.filter((id) => id !== 'power'), 'drives', 'camera'].sort());
  assert.ok(Object.values(GROUPS).flat().includes('camera') && Object.keys(GROUPS).join() === 'Control,Monitor');
  td.add({ id: 'disturb', title: 'Disturb' });
  assert.equal(td.tabs.item('disturb').title, 'Disturb');
  td.tabs.offer({ disturb: false });
  assert.equal(td.tabs.item('disturb'), null, 'what this machine cannot use is not in the menu');
});

// a control of the page as the palette picks it: the palette scrolls it into view and focuses it
const controlNode = () => Object.assign(document.createElement('button'), { scrolled: 0, focused: 0, scrollIntoView() { this.scrolled++; }, focus() { this.focused++; } });
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};

test('the palette lists the page\'s controls by their words and window, filters them, and moves to one (it has no sender)', () => {
  const pause = controlNode(), drag = controlNode();
  const p = palette({ controls: () => [{ node: pause, name: 'Pause', where: 'Console', hint: '' }, { node: drag, name: 'Drag', where: 'Console', hint: 'the drag tool' }] });
  p.open(true);
  assert.equal(p.isOpen(), true);
  const names = () => [...p.root.querySelectorAll('.pal-row b')].map((b) => b.textContent);
  assert.deepEqual(names(), ['Pause', 'Drag']);
  const input = p.root.querySelector('input');
  input.value = 'dra';
  input.dispatchEvent(new Event('input'));
  assert.deepEqual(names(), ['Drag'], 'the filter matches the words, the window and the hint');
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
  assert.equal(drag.scrolled, 1, 'Enter moves to the control');
  assert.equal(drag.focused, 1);
  assert.equal(pause.scrolled, 0);
  assert.equal(p.isOpen(), false, 'and the palette closes');
});

test('the palette rows are kit buttons (the control\'s name on the button), with no listbox or option role on the hand-made list', () => {
  const p = palette({ controls: () => [{ node: controlNode(), name: 'Pause', where: 'Console', hint: '' }] });
  p.open(true);
  const all = [p.root, ...p.root.querySelectorAll('*')];
  assert.ok(all.every((n) => n.getAttribute?.('role') !== 'option' && n.getAttribute?.('role') !== 'listbox'), 'no option or listbox role: the rows are buttons');
  const row = all.find((n) => n.getAttribute?.('class')?.split(' ').includes('pal-row'));
  assert.equal(row.tagName, 'BUTTON', 'the name sits on the row button, the kit control that picks it');
  assert.equal(row.textContent.includes('Pause'), true, 'the control\'s own words are on the button');
  assert.equal(row.getAttribute('class').split(' ').includes('pal-row'), true, 'the row keeps the palette look class');
});
