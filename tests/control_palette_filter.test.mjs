// The ⌘K palette (web/control/palette.js): typing (an input event) filters the page's controls and puts the selection back on the first
// hit; the arrows move the selection. Runs on tests/dom.mjs (happy-dom).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install, listeners } from 'hwc/test-dom.mjs';

install();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
const { pageControls, palette } = await import('../web/control/palette.js');
const { policy } = await import('hwc/control/policy.js');
const lights = () => document.querySelectorAll('.spot').length;
// the palette is on the page (a browser focuses only a node in the document): mounted in the body, as the console mounts it
const mount = (o = undefined) => { const p = palette(o); document.body.append(p.root); return p; };

const control = (name, where, hint) => ({ node: document.createElement('button'), name, where, hint });
const ROWS = [
  control('Calibrate', 'Machine', 'Photo, correct, go home, confirm'),
  control('Go home', 'Pose control', 'recalls home'),
  control('Park', 'Machine', 'Lower to rest, then let go'),
];
const key = (input, k) => listeners(input, 'keydown').forEach((fn) => fn({ type: 'keydown', key: k, target: input }));
const items = (p) => [...p.root.querySelectorAll("*")].filter((n) => n.tagName === 'LI');
const rows = (p) => [...p.root.querySelectorAll("*")].filter((n) => n.tagName === 'BUTTON' && n.className.includes('pal-row'));

test('typing filters the controls and resets the selection to the first hit (an input event)', () => {
  const p = mount({ controls: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  assert.equal(items(p).length, 3);
  key(input, 'ArrowDown');
  key(input, 'ArrowDown');
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 2, 'the arrows moved the selection to the third control');
  input.value = 'cal';
  input.dispatchEvent(new Event('input'));
  assert.deepEqual(rows(p).map((b) => b.querySelector('b').textContent), ['Calibrate', 'Go home'], 'the list is the matches');
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 0, 'the selection is back on the first hit');
});

const list = (p) => [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'UL');
test('the rows are out of the tab order: the input is the palette\'s only tab stop', () => {
  const p = mount({ controls: () => ROWS });
  p.open(true);
  const rs = rows(p);
  assert.equal(rs.length, 3);
  for (const r of rs) assert.equal(r.getAttribute('tabindex'), '-1', `${r.textContent} is not a tab stop`);
  const stops = [...p.root.querySelectorAll("*")].filter((n) => (n.tagName === 'INPUT' || n.tagName === 'BUTTON') && n.getAttribute('tabindex') !== '-1');
  assert.deepEqual(stops.map((n) => n.tagName), ['INPUT']);
});

test('a press on a row keeps the focus in the input (its mousedown is prevented), and the click still picks it', () => {
  const p = mount({ controls: () => ROWS });
  p.open(true);
  const rs = rows(p);
  let prevented = 0;
  for (const fn of listeners(list(p), 'mousedown') ?? []) fn({ type: 'mousedown', target: rs[1], preventDefault: () => { prevented++; } });
  assert.equal(prevented, 1, 'the mousedown on the list is prevented, so focus does not move to the row');
});

test('the highlighted row carries aria-current="true" and no other row does; the arrows move it', () => {
  const p = mount({ controls: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  const current = () => rows(p).map((r) => r.getAttribute('aria-current'));
  assert.deepEqual(current(), ['true', null, null]);
  key(input, 'ArrowDown');
  assert.deepEqual(current(), [null, 'true', null], 'moved off the first row: it is removed there');
  key(input, 'ArrowUp');
  assert.deepEqual(current(), ['true', null, null]);
});

test('Tab and Shift+Tab in the input are prevented: the palette stays open and the focus stays on the input (a modal)', () => {
  const p = mount({ controls: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  input.focus();
  for (const shiftKey of [false, true]) {
    let prevented = 0;
    for (const fn of listeners(input, 'keydown')) fn({ type: 'keydown', key: 'Tab', shiftKey, target: input, preventDefault: () => { prevented++; } });
    assert.equal(prevented, 1, `Tab (shift ${shiftKey}) is default-prevented`);
    assert.equal(p.isOpen(), true, 'Tab does not close the palette');
    assert.equal(globalThis.document.activeElement, input, 'the focus stays on the input');
  }
});

// an IME's composition is the IME's: while isComposing, Enter, the arrows and Tab neither move the selection, pick a verb, nor
// are default-prevented
test('while an IME composes (isComposing), the input keys are not the palette\'s: no preventDefault, no move, no pick', () => {
  const p = mount({ controls: () => ROWS });
  p.open(true);
  const input = [...p.root.querySelectorAll("*")].find((n) => n.tagName === 'INPUT');
  const composing = (k, ev = { isComposing: true }) => {
    let prevented = 0;
    for (const fn of listeners(input, 'keydown')) fn({ type: 'keydown', key: k, ...ev, target: input, preventDefault: () => { prevented++; } });
    return prevented;
  };
  for (const k of ['Enter', 'ArrowDown', 'Tab']) assert.equal(composing(k), 0, `${k} is not default-prevented while composing`);
  // Safari ends the composition before the committing Enter keydown: isComposing is false there, keyCode is 229
  for (const k of ['Enter', 'ArrowDown', 'Tab']) assert.equal(composing(k, { isComposing: false, keyCode: 229 }), 0, `${k} with keyCode 229 is not default-prevented`);
  assert.equal(items(p).findIndex((li) => li.className === 'sel'), 0, 'the selection did not move');
  assert.equal(p.isOpen(), true, 'Enter did not pick the first control');
});

// the focus: opening remembers the element that had it (the ⌘K button, or the body); closing gives it back while that node is on the page
test('closing the palette gives the focus back to the element that had it when it opened', () => {
  const p = mount({ controls: () => ROWS });
  const opener = document.createElement('button');
  document.body.append(opener);
  opener.focus();
  p.open(true);
  assert.notEqual(document.activeElement, opener, 'the input has the focus while open');
  p.close();
  assert.equal(document.activeElement, opener, 'the opener has the focus again');
});

test('with no element of its own (the body had the focus), closing puts the focus back on the body', () => {
  const p = mount({ controls: () => ROWS });
  document.activeElement?.blur(); // nothing has the focus: the body does
  p.open(true);
  p.close();
  assert.equal(document.activeElement, document.body);
});

test('an opener that has left the page is not focused on close', () => {
  const p = mount({ controls: () => ROWS });
  const gone = document.createElement('button');
  document.body.append(gone);
  gone.focus();
  p.open(true);
  gone.remove();
  p.close();
  assert.notEqual(document.activeElement, gone, 'a node no longer on the page is not focused');
});

test('the rows are the controls on show, by their own words and window; a hidden one is not there, and a pick only moves to it', () => {
  document.body.replaceChildren();
  const win = document.createElement('div');
  win.className = 'win';
  win.innerHTML = '<span class="name">Machine</span><button data-verb="power.enable" title="Turn on">Enable</button><button data-verb="power.clear" hidden>Clear</button>'
    + '<input data-verb="follow" aria-label="Follow"><button data-verb="power.enable">Enable</button>';
  document.body.append(win);
  assert.deepEqual(pageControls().map(({ name, where, hint }) => [name, where, hint]), [['Enable', 'Machine', 'Turn on'], ['Follow', 'Machine', '']]);
  let pressed = 0;
  const enable = win.querySelector('button');
  enable.addEventListener('click', () => { pressed++; });
  enable.scrollIntoView = () => {};
  const p = mount();
  p.open(true);
  rows(p)[0].click();
  assert.equal(p.isOpen(), false);
  assert.equal(document.activeElement, enable);
  assert.equal(pressed, 0);
});

test('a group is its controls, not one row of their words run together; an icon and a list go by their label', () => {
  document.body.replaceChildren();
  const win = document.createElement('div');
  win.className = 'win';
  win.innerHTML = '<span class="name">Pitcher</span><button data-verb="sim.remove" aria-label="Take the ball away">×</button>'
    + '<div data-verb="sim.disturb"><button>Drag</button><button>Hit</button></div><span data-verb="claim">you</span>'
    + '<label data-verb="sim.kind"><select aria-label="Ball"><option>golf</option><option>tennis</option></select></label>';
  document.body.append(win);
  assert.deepEqual(pageControls().map((c) => c.name), ['Take the ball away', 'Drag', 'Hit', 'Ball']);
});

// ---- the light on the control it found (spotlight.js), and the window it is in ----
const closedWindow = (want) => {
  document.body.replaceChildren();
  const win = document.createElement('div');
  win.className = 'win';
  win.id = 'win-recorder';
  win.hidden = true;
  win.innerHTML = '<span class="name">Recorder</span><button data-verb="rec.start">Record</button><button data-verb="rec.end" hidden>End</button>';
  document.body.append(win);
  const opened = [];
  return { win, opened, windows: { item: (id) => (id === 'recorder' ? { want } : null), open: (id) => { opened.push(id); win.hidden = false; } } };
};

test('a control in a window that is off the desk is found, and picking it opens the window; what the window itself hides, or a window that waits for its mode, is not', () => {
  const { win, opened, windows } = closedWindow(true);
  const p = mount({ windows });
  p.open(true);
  assert.deepEqual(rows(p).map((b) => b.querySelector('b').textContent), ['Record']);
  rows(p)[0].click();
  assert.deepEqual([opened, win.hidden, document.activeElement.textContent], [['recorder'], false, 'Record']);
  assert.deepEqual(pageControls(closedWindow(false).windows), []);
});

test('the light goes by itself, at once at a press or a key, and there is one at a time', async () => {
  const pickOne = () => { const p = mount({ controls: () => [ROWS[0]] }); p.open(true); rows(p)[0].click(); };
  document.body.replaceChildren(ROWS[0].node);
  pickOne();
  pickOne();
  assert.equal(lights(), 1);
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', repeat: true }));
  assert.equal(lights(), 1, 'the Enter that picked it, still held, does not end it');
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
  assert.equal(lights(), 0);
  pickOne();
  window.dispatchEvent(new Event('pointerdown'));
  assert.equal(lights(), 0);
  pickOne();
  await new Promise((r) => { setTimeout(r, policy.spotlight.ms + 100); });
  assert.equal(lights(), 0, 'nothing is left on the page');
  assert.equal(ROWS[0].node.className, '', 'nor on the control');
});

test('the Enter that picks, held or not, never reaches the control it moved to; the next press does', () => {
  const p = mount({ controls: () => [ROWS[0]] });
  p.open(true);
  const press = (target, repeat) => { const e = new KeyboardEvent('keydown', { key: 'Enter', repeat, bubbles: true, cancelable: true }); target.dispatchEvent(e); return e.defaultPrevented; };
  assert.equal(press(p.root.querySelector('input'), false), true);
  assert.equal(document.activeElement, ROWS[0].node);
  assert.deepEqual([press(ROWS[0].node, true), press(ROWS[0].node, true), press(ROWS[0].node, false), press(ROWS[0].node, true)], [true, true, false, false]);
});

test('picking a control leaves what has the page to itself (a recording playing) before it lights the control; opening and closing the palette does not', () => {
  const left = [];
  const p = mount({ controls: () => [ROWS[0]], leave: () => left.push(lights()) });
  p.open(true);
  p.open(false);
  assert.deepEqual(left, []);
  p.open(true);
  rows(p)[0].click();
  assert.deepEqual(left, [0]);
  window.dispatchEvent(new Event('pointerdown'));
});

test('what is typed is a control\'s own name before its window\'s', () => {
  const p = mount({ controls: () => [control('Fan', 'Fan & lamp', ''), control('Lamp', 'Fan & lamp', '')] });
  p.open(true);
  const input = p.root.querySelector('input');
  input.value = 'lamp';
  input.dispatchEvent(new Event('input'));
  assert.deepEqual(rows(p).map((b) => b.querySelector('b').textContent), ['Lamp', 'Fan']);
});
