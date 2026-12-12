// The Vision card's readouts on two host replies (web/control/calibrate/vision.js and its vision-rows.js / vision-paint.js split): the
// card's structure after a live reply (rows, a τ, Follow on) and after an off reply (a busy measurement, a result), and the polls it sends
// (the since the rows reach). The record tests/control_vision_card.golden.json is taken from the code before the split (RECORD_VISION_GOLDEN=1
// rewrites it), so a readout that changes its words, its tone, its hot row or its since fails here.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { test } from 'node:test';
import { install } from './dom.mjs';
import './control_rows.mjs';
import { noAsk } from './wire_ask.mjs';

process.env.TZ = 'Asia/Taipei'; // the record's clock times (toLocaleTimeString) are this zone's: a node in UTC read 8 h off (#754)
install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.requestAnimationFrame ??= () => 0;
const { visionCal } = await import('../web/control/calibrate/vision.js');
const { setVerbs } = await import('../web/control/verbmsg.js');
setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8')));

const GOLDEN = new URL('./control_vision_card.golden.json', import.meta.url);
const ATTRS = ['class', 'role', 'hidden', 'data-verb', 'data-widget', 'data-tone', 'aria-label', 'download', 'type', 'title'];
function dump(node) {
  if (node.nodeType === 3) return node.textContent;
  const attrs = Object.fromEntries(ATTRS.filter((a) => node.hasAttribute?.(a)).map((a) => [a, node.getAttribute(a)]));
  return { tag: node.tagName.toLowerCase(), attrs, disabled: node.disabled ?? null, kids: [...node.childNodes].map(dump).filter((k) => k !== '') };
}

const row = (at, extra) => ({ at, ok: true, e_deg: [0.1, -0.7, 0.2, 0, 0.05, -0.01], rms_deg: 0.02, rms_px: 1.1, corners: 24, trusted: true, sigma_deg: 0.01,
  speed_deg_s: 3.2, tau_known: true, ...extra });
const LIVE = { live: true, busy: false, trust_px: 2, limit_deg: 0.6, rows: [row(100), row(101.5, { e_deg: [0.8, 0.1, 0, 0, 0, 0] }), row(102, { ok: false, why: 'board not detected' })],
  last: row(102, { ok: false, why: 'board not detected' }), tau: { s: 0.0123, sd_s: 0.0011, lag: { ok: true, n: 5 }, store_error: null },
  follow: { on: true, counts: { applied: 2, used: 5 }, events: [{ at: 101, legs: [1, 2], deg: [0.5, -0.7] }] }, stream: { error: null }, progress: null, result: null };
const OFF = { live: false, busy: true, trust_px: 2, limit_deg: 0.6, rows: [row(103, { e_deg: [0.6, 0, 0, 0, 0, 0] }), row(102.5)],
  last: row(103, { e_deg: [0.6, 0, 0, 0, 0, 0], trusted: false }), tau: null, // 0.6: exactly the limit (hot at >=)
  follow: { on: false, counts: { applied: 0, used: 0 }, events: [] },
  progress: { job: 'calibrate', step: 'zero', n: 3, k: 1 }, result: { at: 104, ok: false, msg: 'the legs are not in reach' } };

test('the Vision card after a live reply and after an off reply: its DOM and the polls it sends match the record', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m), onRefuse: () => {} });
  v.update(LIVE);
  const afterLive = dump(v.root);
  v.update(OFF);
  const afterOff = dump(v.root);
  v.read();
  const out = { afterLive, afterOff, sent: sent.map((m) => ({ ...m })) };
  const text = `${JSON.stringify(out, null, 1)}\n`;
  if (process.env.RECORD_VISION_GOLDEN) writeFileSync(GOLDEN, text);
  assert.equal(text, readFileSync(GOLDEN, 'utf8'), 'the Vision card differs from the record (tests/control_vision_card.golden.json)');
});

test('a row is taken once: a reply that repeats the last row’s time adds nothing to the poll’s since', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m), onRefuse: () => {} });
  v.update({ ...LIVE, rows: [row(100)] });
  v.update({ ...LIVE, rows: [row(100)] });
  v.read();
  assert.equal(JSON.stringify(sent.at(-1)).includes('"since":100'), true, 'the poll asks for the rows after 100');
});

test('a Follow press asks the host for the change from its state (the toggle reverts to the host\'s until the reply)', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m), onRefuse: () => {} });
  v.update({ ...LIVE, follow: { on: true, counts: { applied: 0, used: 0 }, events: [] } });
  const toggle = v.root.querySelector('.cal-follow');
  (toggle.querySelector('button') ?? toggle).click();
  const msg = JSON.stringify(sent.at(-1));
  assert.ok(msg.includes('"on":false') || msg.includes('"on": false'), 'the press asks for off, as the host is on: ' + msg);
});
