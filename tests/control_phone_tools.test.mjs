// The phone's ⋯ menu closes when a tool is picked in its Drag | Disturb seg (web/control/win/phone.js). The tools row is the console's
// (console.js tools(router)): a .tools div holding a kit seg, whose options are buttons with the tool's pictogram inside; the labels are
// the console's own (the test below reads them from console.js, so a rename there fails here). Runs on
// happy-dom (the real kit and the real markup), not on a fake whose closest() answers what the test wants.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Window } from 'happy-dom';

const win = new Window({ url: 'http://localhost/' });
globalThis.window = win;
globalThis.document = win.document;
win.matchMedia = () => ({ matches: true, addEventListener() {} });
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const { phoneShell } = await import('hwc/control/win/phone.js');
const { PLAN, phoneGroups } = await import('../web/control/plan.js');
const { seg } = await import('hwc/control/ui.js');

// the console's bar: the ⋯ button (phone.js makes it, class more) and the tools row, as console.js lays them out
function setup() {
  const bar = document.createElement('nav');
  const more = document.createElement('div');
  const tools = document.createElement('div');
  tools.className = 'tools';
  const pic = (label) => { const s = document.createElement('span'); s.className = 'tool-l'; s.textContent = label; return s; };
  const s = seg({ options: [{ id: 'move', label: pic('Drag') }, { id: 'disturb', label: pic('Disturb') }], size: 'sm', label: 'Tool', onChange: () => {} });
  tools.append(s.root);
  bar.append(tools);
  document.body.append(bar);
  phoneShell({ desk: document.createElement('div'), bar, onCover: () => {}, groups: phoneGroups(PLAN), key: 'test.phone' });
  const button = bar.querySelector('.more');
  return { bar, button, s, tools, more };
}
// the console builds its tools row with these two labels (console.js tools(router): tool('move', 'Drag'), tool('hand', 'Disturb'))
test('the tools row the fixture models is labelled as the console labels it: Drag and Disturb', async () => {
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(`${process.env.HWC_WEB}/control/console.js`, 'utf8'); // hwc's console (tools/node-test.sh sets HWC_WEB)
  assert.match(src, /tool\('move', 'Drag'\)/, 'console.js labels the move tool Drag');
  assert.match(src, /tool\('hand', 'Disturb'\)/, 'console.js labels the hand tool Disturb');
  const { s } = setup();
  assert.equal(s.button('move').textContent, 'Drag');
  assert.equal(s.button('disturb').textContent, 'Disturb');
});

const press = (node) => node.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
const expanded = (n) => n.getAttribute('aria-expanded');

test('a tool picked from the ⋯ menu (a press on its pictogram inside the seg) shuts the menu', () => {
  const { bar, button, s } = setup();
  press(button);
  assert.equal(expanded(button), 'true', 'the menu is open');
  assert.ok(bar.classList.contains('open'));
  press(s.button('disturb').querySelector('.tool-l'));
  assert.equal(expanded(button), 'false', 'the pick shuts it, and aria-expanded follows');
  assert.ok(!bar.classList.contains('open'));
});

test('a press on the tools row that is not a tool option, or outside the row, leaves the menu as it is', () => {
  const { bar, button, tools } = setup();
  press(button);
  press(tools);
  assert.ok(bar.classList.contains('open'), 'the row itself is not an option');
  const other = document.createElement('span');
  bar.append(other);
  press(other);
  assert.ok(bar.classList.contains('open'), 'a press elsewhere in the bar is not a tool pick');
});

test('a press on a button of the menu outside the tools row, or on a range in it, leaves the menu open', () => {
  const { bar, button } = setup();
  press(button);
  const ghost = document.createElement('button');
  ghost.textContent = 'Ghost';
  const range = document.createElement('input');
  range.type = 'range';
  bar.append(ghost, range);
  press(ghost);
  assert.ok(bar.classList.contains('open'), 'a menu button that is not a tool (Ghost, View) does not shut the menu');
  press(range);
  assert.ok(bar.classList.contains('open'), 'a range inside the menu does not shut it');
  assert.equal(expanded(button), 'true');
});
