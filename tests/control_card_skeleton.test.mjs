// The three cards that share a skeleton (Disturb, Pitcher, Calibrate: a status note, failed, the desk's add) pinned before and after
// they share it (Phase 9, makeCard). Each card is built on a fake desk that records the desk.add() it made, driven through a fixed
// sequence (a refusal, a status line, a configure), and its structure is dumped: the add's fields, and the head, body and end nodes as
// tag, attributes, text and disabled/title state. The dump is compared with tests/control_card_skeleton.golden.json, recorded from the
// code before the change (RECORD_CARD_GOLDEN=1 rewrites it). A card whose DOM or add() call differs from the record changed behaviour.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { test } from 'node:test';
import { install } from './dom.mjs';
import './control_rows.mjs';

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0;
const { disturbCard } = await import('../web/control/disturb/card.js');
const { pitcherCard } = await import('../web/control/catch/pitcher.js');
const { calibratePanel } = await import('../web/control/calibrate/panel.js');
const { setVerbs } = await import('../web/control/verbmsg.js');
setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8')));

const GOLDEN = new URL('./control_card_skeleton.golden.json', import.meta.url);

// a node as plain data: tag, the attributes that matter, disabled and title, and its children (text nodes as strings)
const ATTRS = ['class', 'role', 'hidden', 'viewBox', 'cx', 'cy', 'r', 'x', 'y', 'x1', 'x2', 'y1', 'y2', 'text-anchor', 'width', 'height', 'data-verb', 'data-widget', 'data-min', 'data-c', 'data-only', 'data-tone', 'aria-label', 'aria-live', 'download', 'type'];
function dump(node) {
  if (node.nodeType === 3) return node.textContent;
  const attrs = Object.fromEntries(ATTRS.filter((a) => node.hasAttribute?.(a)).map((a) => [a, node.getAttribute(a)]));
  return { tag: node.tagName.toLowerCase(), attrs, disabled: node.disabled ?? null, title: node.title || null,
    kids: [...node.childNodes].map(dump).filter((k) => k !== '') };
}

// a fake desk: records every add() and gives the card a root holding its head, body and end
function fakeDesk() {
  const adds = [];
  return { adds, add(o) {
    adds.push(o);
    const root = document.createElement('section');
    root.append(...(o.head ?? []), ...(o.body ?? []), ...(o.end ?? []));
    return { root, show() {}, add() {} };
  } };
}
const record = (o) => ({ id: o.id, kind: o.kind, title: o.title, sizes: o.sizes, widths: o.widths,
  head: (o.head ?? []).map(dump), body: (o.body ?? []).map(dump), end: (o.end ?? []).map(dump) });

function build(make) {
  const desk = fakeDesk();
  const card = make(desk, (m) => { void m; return true; });
  return { add: record(desk.adds.at(-1)), status: card.status.text() };
}

test('the three cards: the desk.add fields and the DOM after a fixed sequence match the record', () => {
  const out = {};
  out.disturb = build((desk, send) => {
    const c = disturbCard(desk, send, {});
    c.status.set('a status line', 'ok');
    c.failed('a refused load');
    c.configure({ kinds: {}, limits: {}, massMax: 1, dock: { presets: {} } }, null);
    return c;
  });
  out.pitcher = build((desk, send) => {
    const c = pitcherCard(desk, (action, extra) => send({ action, ...extra }), 40, {});
    c.configure({ balls: ['ball', 'pingpong'], kind: 'ball', drop: null, launch: null, hand: { flick: 900, pushS: 0.3 } });
    c.status.set('a status line', 'bad');
    c.failed('refused: no arc', 'preview');
    c.failed('refused: a throw');
    return c;
  });
  out.calibrate = build((desk, send) => {
    const c = calibratePanel(desk, { send });
    c.hello({ verbs: [] });
    c.status.set('a status line', 'bad');
    c.refused('a refused read');
    return c;
  });
  const text = `${JSON.stringify(out, null, 1)}\n`;
  if (process.env.RECORD_CARD_GOLDEN) writeFileSync(GOLDEN, text);
  assert.equal(text, readFileSync(GOLDEN, 'utf8'), 'a card differs from the record (tests/control_card_skeleton.golden.json): its DOM or desk.add call changed');
});

test('a refused preview clears the arc (onPreview(null)); a refused command does not', () => {
  const previews = [];
  const desk = fakeDesk();
  const c = pitcherCard(desk, () => {}, 40, { onPreview: (t) => previews.push(t) });
  c.failed('refused: a throw');
  assert.deepEqual(previews, [], 'a refused command leaves the arc as it is');
  c.failed('refused: no arc', 'preview');
  assert.deepEqual(previews, [null], 'a refused preview takes the arc away');
  assert.equal(c.status.text(), 'refused: no arc');
});
