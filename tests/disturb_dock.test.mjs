// The Disturb dock and card on a fake DOM (web/control/disturb/guia.js, card.js): every labelled control carries its label
// as an attribute, Move and paused gate the right controls (the tools stay on), Copy answers on the line under the view,
// End loads is on the card's head (no data-c: shown when the dock is closed), the dock's width follows its open state,
// and the CSS keeps the tools clickable in Move (gestui.css). No layout here: the widths are checked in a browser.
// End loads is on the card's head, shown collapsed too (data-c 'also'), and in the top bar beside E-stop while a load acts.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from './fake_dom.mjs';

install();
// the card's event list appends rows with appendChild, which the shared fake DOM leaves out (it has append)
const fakeNode = Object.getPrototypeOf(document.createElement('div'));
fakeNode.appendChild ??= function appendChild(c) { this.append(c); return c; };
const { mountDock } = await import('../web/control/disturb/guia.js');
const { disturbCard } = await import('../web/control/disturb/card.js');
const { copyText } = await import('../web/control/disturb/gmodel.js');
const { DOCK_OPEN, dockPx } = await import('../web/control/disturb/guia.js');
const { plainWords } = await import('../web/control/disturb/ghud.js');

// a dock on a fake window: the router's tool callback is kept so a test can move the tool and the pause
function dock(ctx = {}) {
  const body = document.createElement('div');
  const win = { root: { classList: { add() {}, toggle: () => false, contains: () => false }, style: {}, querySelector: () => body } };
  const router = { busy: () => false, onTool(fn) { this.fn = fn; } };
  const d = mountDock({ win, router, hover() {}, copy() {}, stop() {}, copyable: true, state: () => ({}), set() {},
    weight: () => ({ cancel() {}, dispose() {} }), ...ctx });
  return { d, body, tool: (t) => router.fn(t) };
}
const buttons = (body) => body.querySelectorAll('button');
const kindOf = (b) => (b.className.includes('g-tool') ? 'tool' : b.className.includes('g-ic') ? 'gesture' : 'kind-or-mod');
const labelled = (body, label) => buttons(body).find((b) => b.attrs['aria-label']?.startsWith(label));

// How a control is locked: the kit's buttons, seg options and toggles are aria-disabled while locked (lock.js), an input natively
// disabled. The dock's buttons are all kit buttons now, so either mark counts as locked.
const mechanism = () => (b) => b.getAttribute('aria-disabled') === 'true' || b.disabled === true;

test('the dock\'s labels are attributes, not JS expandos (aria-label is what readers and selectors see)', () => {
  const { body } = dock();
  const all = buttons(body);
  assert.ok(all.length >= 14, 'kinds, mods, seven gestures and three tools');
  for (const b of all) {
    assert.equal(typeof b.attrs['aria-label'], 'string', `${b.textContent}: aria-label attribute`);
    assert.equal(b['aria-label'], undefined, 'no expando');
  }
  const root = body.children[0]; // the dock: note, kind row, modifiers, gestures, tools
  assert.equal(root.children[1].attrs.role, 'group', 'the kinds are the kit\'s seg');
  assert.equal(root.children[1].attrs['aria-label'], 'Kind');
});

test('Move: the kind row, the modifiers and the gestures are off, Copy and More stay on, and the dock says why', () => {
  const { body, tool } = dock();
  const off = mechanism();
  tool('move');
  for (const b of buttons(body)) {
    if (kindOf(b) === 'tool') assert.ok(!off(b), `${b.attrs['aria-label']} stays on in Move`);
    else assert.equal(off(b), true, `${b.attrs['aria-label']} is off in Move`);
  }
  const note = body.children[0].children[0];
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, 'Pick ✋ Disturb to use the hands');
});

test('paused: the hands are off and the note says Resume; Copy stays on; back to Disturb, all on again', () => {
  const { d, body, tool } = dock();
  const off = mechanism();
  tool('disturb');
  d.paused(true);
  const gestures = buttons(body).filter((b) => kindOf(b) === 'gesture');
  assert.ok(gestures.every((b) => off(b) === true));
  assert.ok(!off(labelled(body, 'Copy')));
  const note = body.children[0].children[0];
  assert.equal(note.textContent, 'Resume to disturb');
  d.paused(false);
  assert.ok(gestures.every((b) => off(b) === false));
  assert.equal(note.hidden, true);
});

test('the CSS keeps the tools clickable in Move: no pointer-events:none rule covers the whole dock or the tools row', () => {
  const css = readFileSync(new URL('../web/look/gestui.css', import.meta.url), 'utf8');
  const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, sel, body]) => ({ sel: sel.trim(), body }));
  const blocked = rules.filter((r) => /pointer-events\s*:\s*none/.test(r.body));
  for (const r of blocked) {
    const sels = r.sel.split(',').map((s) => s.trim());
    assert.ok(!sels.includes('.gui-a-dock.inert'), 'the whole dock must not be blocked');
    assert.ok(!sels.some((s) => s.includes('.g-tools')), 'the tools row must stay clickable');
  }
  assert.ok(blocked.some((r) => r.sel.includes('.tiles')), 'the gestures are blocked (the kinds are the kit seg: locked, not blocked)');
});

test('Copy answers on the line under the view: nothing yet, no clipboard, copied, refused', async () => {
  const said = [];
  const desk = { add: () => ({ root: document.createElement('section'), show() {} }) };
  const card = disturbCard(desk, () => {}, { onSay: (t, tone) => said.push([t, tone]) });
  card.copyLast();
  assert.deepEqual(said.at(-1), ['Nothing to copy yet', '']);  // (a plain note: the 'tip' tone went with the idle tip, 15da4c53)

  const cmd = { type: 'sim', action: 'disturb', kind: 'tap', size: 4 };
  card.frame({ weight: null, events: [{ cmd, say: 'a tap of 4 N', live: false, metrics: { done: false }, label: 'Click', size: 4, unit: 'N' }] });

  Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true });
  card.copyLast();
  assert.deepEqual(said.at(-1), ['Copy failed: no clipboard here', 'bad']);

  const written = [];
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (t) => { written.push(t); } } }, configurable: true });
  card.copyLast();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(said.at(-1), ['Copied the last load as a command', 'ok']);
  assert.equal(written[0], copyText(cmd));

  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: () => Promise.reject(new Error('denied')) } }, configurable: true });
  card.copyLast();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(said.at(-1), ['Copy failed: denied', 'bad']);
});

test("End loads is a safety control: on the card's head with data-c 'also', so it shows collapsed too", () => {
  let cfg = null;
  const desk = { add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } };
  const sent = [];
  disturbCard(desk, (m) => sent.push(m));
  const stop = cfg.head.find((n) => n.attrs['aria-label'] === 'End loads');
  assert.ok(stop, 'End loads in the head');
  assert.equal(stop.attrs['data-c'], 'also', 'shown in the collapsed title too (desk.css keeps data-c nodes)');
  stop.dispatch('click');
  assert.deepEqual(sent.at(-1), { type: 'sim', action: 'undisturb' });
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
  assert.equal(plainWords('✗ hit · peak 1.5 mm · not settled'), '✗ hit, peak 1.5 mm, not at rest');
  assert.equal(plainWords('Copied the last load as a command'), 'Copied the last load as a command');
});

test('Move: a locked gesture tile and modifier shows the dock\'s reason as its title (lock.js), and unlocks to its own', () => {
  const { body, tool } = dock();
  const gesture = buttons(body).find((b) => kindOf(b) === 'gesture');
  const own = gesture.getAttribute('title');
  tool('move');
  assert.equal(gesture.getAttribute('title'), 'Pick ✋ Disturb to use the hands');
  const mod = labelled(body, 'Click direction');
  assert.equal(mod.getAttribute('title'), 'Pick ✋ Disturb to use the hands');
  tool('disturb');
  assert.equal(gesture.getAttribute('title'), own);
  assert.equal(mod.getAttribute('title'), 'the direction of a click on the ball or the table, with no drag (the arrow shows it)');
});
