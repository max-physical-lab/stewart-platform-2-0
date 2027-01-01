// The Disturb dock and card on happy-dom (web/control/disturb/guia.js, web/control/disturb/card.js): the dock offers exactly three
// actions (Drag, Rotate, Hit) and More; every labelled control carries its label as an attribute; Move and paused gate the actions
// (the tools stay on); the live number is the badge of the lit action; the dock's width follows its open state; and the CSS keeps the
// tools clickable in Move (gestui.css). No layout here: the widths are checked in a browser.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
// the card's event list appends rows with appendChild, which happy-dom leaves out (it has append)
const fakeNode = Object.getPrototypeOf(document.createElement('div'));
fakeNode.appendChild ??= function appendChild(c) { this.append(c); return c; };
const { mountDock, DOCK_OPEN, dockPx } = await import('../web/control/disturb/guia.js');
const { disturbCard } = await import('../web/control/disturb/card.js');
const { ACTIONS } = await import('../web/control/disturb/gmodel.js');
const { plainWords } = await import('../web/control/disturb/ghud.js');

// a dock on a fake window: the router's tool callback is kept so a test can move the tool and the pause
function dock(ctx = {}) {
  const body = document.createElement('div');
  const win = { root: { classList: { add() {}, toggle: () => false, contains: () => false }, style: { setProperty() {}, removeProperty() {} }, querySelector: () => body } };
  const router = { onTool(fn) { this.fn = fn; } };
  const d = mountDock({ win, router, state: () => ({ action: 'drag' }), set() {}, ...ctx });
  return { d, body, tool: (t) => router.fn(t) };
}
const buttons = (body) => body.querySelectorAll('button');
const isTool = (b) => b.className.includes('g-tool');
const actionTiles = (body) => buttons(body).filter((b) => !isTool(b));
const labelled = (body, label) => buttons(body).find((b) => b.getAttribute('aria-label')?.startsWith(label));

// How a control is locked: the kit's buttons, seg options and toggles are aria-disabled while locked (lock.js), an input natively disabled
const off = (b) => b.getAttribute('aria-disabled') === 'true' || b.disabled === true;

test('the dock offers exactly three actions, Drag, Rotate and Hit, and the More tool: nothing else to press', () => {
  const { body } = dock();
  const tiles = actionTiles(body);
  assert.deepEqual(tiles.map((b) => b.getAttribute('aria-label').split(':')[0]), ['Drag', 'Rotate', 'Hit']);
  assert.deepEqual(ACTIONS.map(([, name]) => name), ['Drag', 'Rotate', 'Hit']);
  assert.equal(buttons(body).length, 4, 'three actions and More');
  assert.deepEqual(buttons(body).filter(isTool).map((b) => b.getAttribute('aria-label')), ['More']);
  assert.equal(body.children[0].children[1].children[0].getAttribute('role'), 'group', 'the actions are the kit\'s seg');
  assert.equal(body.children[0].children[1].children[0].getAttribute('aria-label'), 'Action');
});

test('the dock\'s labels are attributes, not JS expandos (aria-label is what readers and selectors see)', () => {
  const { body } = dock();
  for (const b of buttons(body)) {
    assert.equal(typeof b.getAttribute('aria-label'), 'string', `${b.textContent}: aria-label attribute`);
    assert.equal(b['aria-label'], undefined, 'no expando');
  }
});

test('Move: the actions are off, More stays on, and the dock says why; its title is the reason and goes back when unlocked', () => {
  const { body, tool } = dock();
  const own = actionTiles(body)[0].getAttribute('title');
  tool('move');
  for (const b of actionTiles(body)) assert.equal(off(b), true, `${b.getAttribute('aria-label')} is off in Move`);
  assert.ok(!off(labelled(body, 'More')), 'More stays on in Move');
  assert.equal(actionTiles(body)[0].getAttribute('title'), 'Pick ✋ Disturb to use the hands');
  const note = body.children[0].children[0];
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, 'Pick ✋ Disturb to use the hands');
  tool('disturb');
  assert.equal(actionTiles(body)[0].getAttribute('title'), own);
});

test('paused: the actions are off and the note says Resume; More stays on; back to Disturb, all on again', () => {
  const { d, body, tool } = dock();
  tool('disturb');
  d.paused(true);
  assert.ok(actionTiles(body).every((b) => off(b)));
  assert.ok(!off(labelled(body, 'More')));
  const note = body.children[0].children[0];
  assert.equal(note.textContent, 'Resume to disturb');
  d.paused(false);
  assert.ok(actionTiles(body).every((b) => !off(b)));
  assert.equal(note.hidden, true);
});

test('the lit action is the one the model holds: a press asks the model, and a refused press puts the model\'s back', () => {
  const asked = [];
  const { d, body } = dock({ set: (p) => asked.push(p) }); // the model refuses: nothing changes
  const lit = () => actionTiles(body).filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.getAttribute('aria-label').split(':')[0]);
  assert.deepEqual(lit(), ['Drag']);
  labelled(body, 'Hit').dispatchEvent(new Event('click'));
  assert.deepEqual(asked, [{ action: 'hit' }]);
  assert.deepEqual(lit(), ['Drag'], 'the refused press: the held action is lit again');
  d.sync(null, { action: 'rotate' });
  assert.deepEqual(lit(), ['Rotate'], 'the model moved: the dock follows');
});

test('the live number is the badge of the lit action: the impulse while a hit charges, nothing otherwise', () => {
  const { d, body } = dock();
  const badges = () => body.querySelectorAll('.g-badge').map((b) => b.textContent);
  d.sync({ phase: 'charge', key: 'plate', J: 0.5, unit: 'N·s' }, { action: 'hit' });
  assert.deepEqual(badges(), ['', '', '0.5 N·s']);
  d.sync({ phase: 'drag', key: 'plate' }, { action: 'hit' });
  assert.deepEqual(badges(), ['', '', '']);
  d.sync(null, { action: 'drag' });
  assert.deepEqual(badges(), ['', '', '']);
});

// Move: the kit locks the actions (aria-disabled, a click swallowed, the reason as the title), so the dock itself takes the pointer and a
// mouse user sees the reason; the CSS blocks nothing of the dock
test('the CSS blocks no dock or tools row in Move: the kit locks the controls, the title shows the reason', () => {
  const css = readFileSync(new URL('../web/look/gestui.css', import.meta.url), 'utf8');
  const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, sel, body]) => ({ sel: sel.trim(), body }));
  const blocked = rules.filter((r) => /pointer-events\s*:\s*none/.test(r.body)).flatMap((r) => r.sel.split(',').map((x) => x.trim()));
  assert.ok(!blocked.some((s) => /\.gui-a-dock(\.inert)?$/.test(s)), 'the dock itself is not blocked');
  assert.ok(!blocked.some((s) => /\.g-tiles$/.test(s)), 'the tiles wrapper is not blocked (the kit locks it)');
  assert.ok(!blocked.some((s) => s.includes('.g-tools')), 'the tools row stays clickable');
});

test('the card has one size and no head control; the open state sets the width', () => {
  let cfg = null;
  const desk = { add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } };
  disturbCard(desk);
  assert.deepEqual(cfg.head, [], 'no head control');
  assert.deepEqual(cfg.sizes, ['m'], 'one size: the open state sets the width');
});

test("the dock's width: the card's when open, the content's (max-content) when closed", () => {
  const root = (open) => ({ classList: { contains: (c) => open && c === 'open' } });
  assert.equal(DOCK_OPEN, '300px');
  assert.equal(dockPx(root(true)), '300px');
  assert.equal(dockPx(root(false)), 'max-content');
});

test('the result line reads in plain words: at rest after, not at rest, peak kept', () => {
  assert.equal(plainWords('✓ 1.2 s · peak 0.03 mm · settled 0.0 s'), '✓ 1.2 s, peak 0.03 mm, at rest after 0.0 s');
  assert.equal(plainWords('✗ Hit 0.08 N·s · peak 1.5 mm · not settled'), '✗ Hit 0.08 N·s, peak 1.5 mm, not at rest');
});
