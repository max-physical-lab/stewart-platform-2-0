// web/control/disturb/gesture.js on the happy path: each kind’s press, drag and release sends the host primitives the mapping names
// (a tap an impulse; a push a stream and its end; a Hold the stream, its end, then the hold; a Wind the gust at the wind’s size; a
// Shift release a hold in any kind; a Sine with no wiggle a result; a cancel the stream’s end). The rig is the refusal test’s.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');
const { impulseOf } = await import('../web/control/disturb/gmodel.js');

const ev = (x, y, shiftKey = false) => ({ pointerId: 1, clientX: x, clientY: y, pointerType: 'mouse', shiftKey });
const noop = () => {};

// a hand on the plate's centre (xy: the press's point on the plate), its stream's cap: capFor() (may change between moves).
// sendOk(msg) is the link's answer (true sent, false refused down); screen is the HUD's line as web/control/disturb/view.js shows it (say, result, clearSay)
function rig({ xy = [0, 0], capFor = () => 10, cancelOnFail = true, kind = 'hit', sendOk = () => true } = {}) {
  const sent = [], failures = [], log = [], screen = { line: null };
  let claimed = null, gesture = null;
  const router = { add(spec) { claimed = spec; }, tool: () => 'disturb', use: noop };
  const P0 = { x: 0, y: 0, z: 0, toArray: () => [0, 0, 0] };
  const picker = { pick: () => ({ key: 'plate', P: P0, xy }), flat: (e) => ({ x: e.clientX, y: e.clientY, toArray: () => [e.clientX, e.clientY, 0] }),
    plateXY: (e) => ({ xy: [e.clientX, e.clientY] }), radiusPx: () => 100 };
  const loads = { plateNormal: () => ({ negate: () => ({ toArray: () => [0, 0, -1] }), toArray: () => [0, 0, 1] }) }; // the press pushes down
  const state = { pct: 100, kind, lift: false, dir: 0, twist: 1 };
  const caps = () => ({ stream: { force: capFor(), torque: 1, ball: 10, base: 1 }, hit: { force: 10, torque: 1, ball: 10, base: 1 } });
  const hud = { ring: noop, arrow: noop, twist: noop, ripple: noop, hover: noop,
    say: (t) => { screen.line = t; log.push(['say', t]); }, clearSay: () => { screen.line = null; log.push(['clearSay']); },
    result: (t) => { screen.line = t; log.push(['result', t]); } };
  gesture = attachGesture({}, loads, hud, picker, router, { send: (m) => { sent.push(m); log.push(['send']); return sendOk(m); },
    enabled: () => true, caps, state: () => state, set: noop, windS: () => 2, ui: (s) => log.push(['ui', s?.phase]),
    failed: (msg) => { failures.push(msg); log.push(['fail']); screen.line = msg; if (cancelOnFail) gesture.cancel(); } }); // web/control/disturb/view.js's failed
  return { sent, failures, log, screen, hand: () => claimed };
}
const disturbs = (sent) => sent.filter((m) => m.action === 'disturb');
const streams = (sent) => sent.filter((m) => m.action === 'stream' && !m.end);
const isEnd = (m) => m.action === 'stream' && m.end === true;
const shape = (sent) => sent.map((m) => m.profile ?? (m.end ? 'end' : 'vec'));

test('a tap (no drag): one impulse, down onto the plate (the normal’s opposite), its size the charge’s impulse; nothing streams', () => {
  const r = rig({ kind: 'hit' });
  const clock = performance.now;
  let t = 1000;
  performance.now = () => t;
  try {
    const h = r.hand().claim(ev(0, 0));
    t += 500; // held half a second
    h.up(ev(0, 0));
  } finally { performance.now = clock; }
  assert.equal(r.sent.length, 1);
  assert.equal(r.sent[0].profile, 'impulse');
  assert.deepEqual(r.sent[0].dir, [0, 0, -1]);
  assert.equal(r.sent[0].size, impulseOf(500, 10), 'the impulse is the charge at the release, the cap 10');
  assert.equal(streams(r.sent).length, 0);
});

test('a push (Hit, drag past the threshold): the stream starts, streams its level, its end is sent on release; no hold', () => {
  const r = rig({ kind: 'hit' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  h.up(ev(50, 0));
  assert.deepEqual(shape(r.sent), ['stream', 'vec', 'end']);
  assert.deepEqual(r.sent[0].dir, [1, 0, 0], 'the push goes along the drag');
  assert.deepEqual(r.sent[1].vec, [5, 0, 0], 'the level: the drag over the radius (0.5) times the cap (10)');
  assert.equal(disturbs(r.sent).some((m) => m.profile === 'hold'), false);
});

test('a Hold: the stream, its end, then the hold at the level the drag had at release', () => {
  const r = rig({ kind: 'hold' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  h.up(ev(50, 0));
  assert.deepEqual(shape(r.sent), ['stream', 'vec', 'end', 'hold']);
  assert.equal(r.sent.at(-1).size, 5);
  assert.deepEqual(r.sent.at(-1).dir, [1, 0, 0]);
});

test('a Wind: no stream; the release sends one gust at the drag’s level, the wind’s size carried as T', () => {
  const r = rig({ kind: 'wind' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  h.up(ev(50, 0));
  assert.equal(streams(r.sent).length + r.sent.filter(isEnd).length, 0, 'a gust streams nothing');
  assert.equal(r.sent.length, 1);
  assert.equal(r.sent[0].profile, 'noise');
  assert.equal(r.sent[0].size, 5);
  assert.equal(r.sent[0].T, 2);
});

test('a Shift release in Hit holds the level in place of the plain release', () => {
  const r = rig({ kind: 'hit' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  h.up(ev(50, 0, true));
  assert.equal(r.sent.at(-1).profile, 'hold', 'Shift on release holds in any kind');
  assert.equal(r.sent.filter(isEnd).length, 1);
});

test('a Sine with no wiggle: the stream ends and the line says no wiggle was detected', () => {
  const r = rig({ kind: 'sine' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  h.up(ev(50, 0));
  assert.equal(r.sent.filter(isEnd).length, 1);
  assert.equal(r.sent.some((m) => m.profile === 'hold' || m.profile === 'noise'), false, 'a wiggle sends no hold or gust');
  assert.equal(r.screen.line, 'No wiggle detected');
});

test('a cancel in the middle of a push ends the stream (its end is sent) and sends nothing else', () => {
  const r = rig({ kind: 'hit' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  r.sent.length = 0;
  h.cancel();
  assert.equal(r.sent.filter(isEnd).length, 1);
  assert.equal(r.sent.some((m) => m.profile === 'hold' || m.profile === 'noise' || m.profile === 'impulse'), false);
});
