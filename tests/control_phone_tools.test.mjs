// The phone's ⋯ menu closes when a tool is picked in its Move | Hand seg (web/control/win/phone.js). The tools row is the console's
// (console.js tools(router)): a .tools div holding a kit seg, whose options are buttons with the tool's pictogram inside. Runs on
// happy-dom (the real kit and the real markup), not on a fake whose closest() answers what the test wants.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Window } from 'happy-dom';

const win = new Window({ url: 'http://localhost/' });
globalThis.window = win;
globalThis.document = win.document;
win.matchMedia = () => ({ matches: true, addEventListener() {} });
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const { phoneShell } = await import('../web/control/win/phone.js');
const { seg } = await import('../web/control/ui.js');

// the console's bar: the ⋯ button (phone.js makes it, class more) and the tools row, as console.js lays them out
function setup() {
  const bar = document.createElement('nav');
  const more = document.createElement('div');
  const tools = document.createElement('div');
  tools.className = 'tools';
  const pic = (label) => { const s = document.createElement('span'); s.className = 'tool-l'; s.textContent = label; return s; };
  const s = seg({ options: [{ id: 'move', label: pic('Move') }, { id: 'disturb', label: pic('Hand') }], size: 'sm', label: 'Tool', onChange: () => {} });
  tools.append(s.root);
  bar.append(tools);
  document.body.append(bar);
  phoneShell({ desk: document.createElement('div'), bar, onCover: () => {} });
  const button = bar.querySelector('.more');
  return { bar, button, s, tools, more };
}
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

test('a locked tool is refused and the menu stays open with the reason; an unlocked tool still shuts it', () => {
  const { bar, button, s } = setup();
  s.lock((id) => (id === 'disturb' ? 'the Hand tool is locked while the drives are on' : null));
  press(button);
  press(s.button('disturb').querySelector('.tool-l'));
  assert.ok(bar.classList.contains('open'), 'the refused pick keeps the menu open, so its reason is seen');
  assert.equal(expanded(button), 'true');
  press(s.button('move').querySelector('.tool-l'));
  assert.equal(expanded(button), 'false', 'a tool that is not locked shuts the menu as before');
});
