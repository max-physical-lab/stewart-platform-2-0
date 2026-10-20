// The Disturb dock and card on a fake DOM (web/control/disturb/guia.js, card.js): every labelled control carries its label
// as an attribute, Move and paused gate the right controls (End loads stays on), Copy answers on the line under the view,
// and the CSS keeps End loads clickable in Move (gestui.css). No layout here: the widths are checked in a browser.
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

// a dock on a fake window: the router's tool callback is kept so a test can move the tool and the pause
function dock(ctx = {}) {
  const body = document.createElement('div');
  const win = { root: { classList: { add() {}, toggle: () => false }, querySelector: () => body } };
  const router = { busy: () => false, onTool(fn) { this.fn = fn; } };
  const d = mountDock({ win, router, hover() {}, copy() {}, stop() {}, copyable: true, state: () => ({}), set() {},
    weight: () => ({ cancel() {}, dispose() {} }), ...ctx });
  return { d, body, tool: (t) => router.fn(t) };
}
const buttons = (body) => body.querySelectorAll('button');
const kindOf = (b) => (b.className.includes('g-tool') ? 'tool' : b.className.includes('g-ic') ? 'gesture' : 'kind-or-mod');
const labelled = (body, label) => buttons(body).find((b) => b.attrs['aria-label']?.startsWith(label));

test('the dock\'s labels are attributes, not JS expandos (aria-label is what readers and selectors see)', () => {
  const { body } = dock();
  const all = buttons(body);
  assert.ok(all.length >= 14, 'kinds, mods, seven gestures and three tools');
  for (const b of all) {
    assert.equal(typeof b.attrs['aria-label'], 'string', `${b.textContent}: aria-label attribute`);
    assert.equal(b['aria-label'], undefined, 'no expando');
  }
  const root = body.children[0]; // the dock: note, kind row, modifiers, gestures, tools
  assert.equal(root.children[1].attrs.role, 'radiogroup');
  assert.equal(root.children[1].attrs['aria-label'], 'Kind');
});

test('Move: the kind row, the modifiers and the gestures are off, End loads and More stay on, and the dock says why', () => {
  const { body, tool } = dock();
  tool('move');
  for (const b of buttons(body)) {
    if (kindOf(b) === 'tool') assert.ok(!b.disabled, `${b.attrs['aria-label']} stays on in Move`);
    else assert.equal(b.disabled, true, `${b.attrs['aria-label']} is off in Move`);
  }
  const note = body.children[0].children[0];
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, 'Pick ✋ Disturb to use the hands');
});

test('paused: the hands are off and the note says Resume; End loads stays on; back to Disturb, all on again', () => {
  const { d, body, tool } = dock();
  tool('disturb');
  d.paused(true);
  const gestures = buttons(body).filter((b) => kindOf(b) === 'gesture');
  assert.ok(gestures.every((b) => b.disabled === true));
  assert.ok(!labelled(body, 'End loads').disabled);
  const note = body.children[0].children[0];
  assert.equal(note.textContent, 'Resume to disturb');
  d.paused(false);
  assert.ok(gestures.every((b) => b.disabled === false));
  assert.equal(note.hidden, true);
});

test('the CSS keeps End loads clickable in Move: no pointer-events:none rule covers the whole dock or the tools row', () => {
  const css = readFileSync(new URL('../web/look/gestui.css', import.meta.url), 'utf8');
  const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, sel, body]) => ({ sel: sel.trim(), body }));
  const blocked = rules.filter((r) => /pointer-events\s*:\s*none/.test(r.body));
  for (const r of blocked) {
    const sels = r.sel.split(',').map((s) => s.trim());
    assert.ok(!sels.includes('.gui-a-dock.inert'), 'the whole dock must not be blocked');
    assert.ok(!sels.some((s) => s.includes('.g-tools')), 'the tools row must stay clickable');
  }
  assert.ok(blocked.some((r) => r.sel.includes('.g-grid') && r.sel.includes('.g-seg')), 'the gestures and the kind row are blocked');
});

test('Copy answers on the line under the view: nothing yet, no clipboard, copied, refused', async () => {
  const said = [];
  const desk = { add: () => ({ root: document.createElement('section'), show() {} }) };
  const card = disturbCard(desk, () => {}, { onSay: (t, tone) => said.push([t, tone]) });
  card.copyLast();
  assert.deepEqual(said.at(-1), ['Nothing to copy yet', 'tip']);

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
