// A hand's press whose message the row refuses (a NaN point or a NaN level): the press's refusal goes to the card (ctx.failed, which
// cancels the gesture as web/control/disturb/view.js does), no throw leaves a pointer handler, and nothing is sent after the refusal: not a move's stream,
// not the beat's repeat (gesture.js: startDrag, stopStream). A send the link refuses (it returns false: down) is a refusal the same
// way, and a release whose end or gust is refused keeps its refusal on the line (the say of the release is said before the sends).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';

install();
useVerbRows(); // the page's rows: a message is built from them
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');
const { cmd, NOT_CONNECTED } = await import('../web/control/proto/cmd.js');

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
  const loads = { plateNormal: () => ({ negate() { return this; }, toArray: () => [0, 0, 1] }) };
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
// the log after the first refusal: nothing the page draws or sends
const afterFail = (log) => log.slice(log.findIndex((e) => e[0] === 'fail') + 1);
const isEnd = (m) => m.action === 'stream' && m.end === true;

test('a start the row refuses (a NaN point) is the card’s refusal: no throw out of the move, one refusal, nothing sent after it', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = rig({ xy: [NaN, 0] });
  const h = r.hand().claim(ev(0, 0));
  assert.doesNotThrow(() => h.move(ev(50, 0)));
  assert.equal(r.failures.length, 1);
  assert.deepEqual(r.sent, []);
  assert.doesNotThrow(() => { t.mock.timers.tick(1000); h.move(ev(60, 0)); h.up(ev(60, 0)); });
  assert.equal(r.failures.length, 1, 'no further refusal after the gesture is over');
  assert.deepEqual(r.sent, []);
});

test('a stream the row refuses (a NaN level) stops the press: advancing 1000 ms sends and refuses nothing more', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let cap = 10;
  const r = rig({ capFor: () => cap });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0)); // the start: sent
  assert.equal(r.sent[0].action, 'disturb', 'the start is sent');
  cap = NaN; // the next level is NaN: the stream is refused
  assert.doesNotThrow(() => { h.move(ev(60, 0)); t.mock.timers.tick(40); }); // the stream is flushed at its SEND_MS slot
  assert.equal(r.failures.length, 1);
  const before = r.sent.length;
  t.mock.timers.tick(1000);
  assert.equal(r.failures.length, 1, 'the beat is stopped with the press: no repeat refusal');
  assert.equal(r.sent.length, before, 'no stream goes out after the refusal');
});

test('a refused start ends the press even where the card does not cancel it: no stream follows the refusal', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = rig({ xy: [NaN, 0], cancelOnFail: false });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  assert.equal(r.failures.length, 1);
  assert.doesNotThrow(() => { h.move(ev(70, 0)); h.up(ev(70, 0)); t.mock.timers.tick(1000); });
  assert.equal(r.failures.length, 1);
  assert.deepEqual(r.sent, []);
});

// the press's clock: performance.now() moves by hand, so a stream is flushed in its move (no timer)
test('a drag stream the row refuses inside the move ends the press there: no live line, drag phase or send follows the refusal', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  let cap = 10;
  const r = rig({ capFor: () => cap });
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0)); // the start and its first stream: sent
  assert.equal(r.failures.length, 0);
  cap = NaN; // the next level is NaN: its stream is refused synchronously
  now += 100;
  assert.doesNotThrow(() => h.move(ev(60, 0)));
  assert.equal(r.failures.length, 1);
  const tail = afterFail(r.log);
  assert.deepEqual(tail.filter((e) => e[0] === 'say' || (e[0] === 'ui' && e[1] === 'drag')), [], 'no live line or drag phase after the refusal');
  assert.ok(tail.filter((e) => e[0] === 'send').length <= 1 && (tail.length === 0 || JSON.stringify(r.sent.at(-1)).includes('"end":true')), 'after the refusal only the stream end (the host had a stream open) is sent');
});

test('a Hold release whose end the row refuses sends no hold: the refusal ended the press', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  const real = cmd.build;
  t.mock.method(cmd, 'build', (verb, action, body) => { if (body?.end) throw new Error('the end is refused'); return real.call(cmd, verb, action, body); });
  const r = rig({ kind: 'hold' });
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0)); // the start: streaming
  now += 100; h.move(ev(60, 0)); // a level held: p.last set
  assert.equal(r.failures.length, 0);
  now += 100;
  assert.doesNotThrow(() => h.up(ev(60, 0)));
  assert.equal(r.failures.length, 1, "the end's refusal");
  assert.deepEqual(afterFail(r.log).filter((e) => e[0] === 'send'), [], 'no hold sent after the refusal');
});

// a release whose send is refused keeps its refusal on the line: the line the release says is cleared before its sends, never after
function releaseRefused(t, kind, shiftKey) {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  const real = cmd.build;
  t.mock.method(cmd, 'build', (verb, action, body) => { if (body?.end || body?.profile === 'noise') throw new Error('the release is refused'); return real.call(cmd, verb, action, body); });
  const r = rig({ kind });
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0));
  now += 100; h.move(ev(60, 0));
  now += 100;
  h.up(ev(60, 0, shiftKey));
  assert.equal(r.failures.length, 1, 'the release is refused once');
  assert.equal(r.screen.line, 'the release is refused', 'the refusal stays on the line');
}
test('a Hold release whose end is refused keeps the refusal on the line', (t) => releaseRefused(t, 'hold', false));
test('a plain release whose end is refused keeps the refusal on the line', (t) => releaseRefused(t, 'hit', false));
test('a Shift release in Hit whose end is refused keeps the refusal on the line', (t) => releaseRefused(t, 'hit', true));
test('a Wind gust the row refuses keeps the refusal on the line', (t) => releaseRefused(t, 'wind', false));


// link.send answers false (down): the press is refused the same way as a row's refusal, at each place a send can be the press's
function linkRefused(sendOk) {
  return rig({ sendOk, kind: 'hold' });
}
test('a stream the link refuses mid-drag ends the press: no live line, drag phase or hold follows', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  let down = false;
  const r = linkRefused((m) => !(down && m.action === 'stream'));
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0)); // the start and its first stream: sent
  assert.equal(r.failures.length, 0);
  down = true;
  now += 100;
  const before = r.sent.length;
  assert.doesNotThrow(() => h.move(ev(60, 0)));
  assert.equal(r.failures[0], NOT_CONNECTED, 'the link refused the stream');
  assert.deepEqual(afterFail(r.log).filter((e) => e[0] === 'say' || (e[0] === 'ui' && e[1] === 'drag')), [], 'no live line or drag phase after it');
  assert.ok(r.sent.slice(before + 1).every(isEnd), 'after the refused stream (sent[before]) only its end is attempted');
  now += 100; h.up(ev(60, 0));
  assert.equal(r.sent.filter((m) => m.profile === 'hold').length, 0, 'no hold sent: the press is gone');
});
test('a start the link refuses ends the press: no stream, beat or hold follows', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = linkRefused((m) => m.action !== 'disturb'); // the start is refused
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  assert.equal(r.failures.length, 1);
  assert.doesNotThrow(() => { h.move(ev(70, 0)); h.up(ev(70, 0)); t.mock.timers.tick(1000); });
  assert.equal(r.failures.length, 1, 'no further refusal: the press is gone');
  assert.equal(r.sent.length, 1, 'only the refused start was attempted');
});
test('a Hold end the link refuses ends the press: no hold is sent after it, and the refusal is on the line', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  const r = linkRefused((m) => !isEnd(m));
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0));
  now += 100; h.move(ev(60, 0));
  now += 100; h.up(ev(60, 0));
  assert.equal(r.failures.length, 1, 'the end refused by the link');
  assert.equal(r.sent.filter((m) => m.profile === 'hold').length, 0, 'no hold sent after the refusal');
  assert.equal(r.screen.line, NOT_CONNECTED, 'the refusal is on the line');
});

// Round 5 (review): a wiggle in Sine is read once as a loop: from then on the hand shows the loop's frequency and streams nothing more
// (gesture.js drag: the loop branch). The hand's wiggle is 1 Hz for 4 s, one move every 50 ms.
test('a wiggle in Sine is looped once read: the hand shows the loop\'s frequency and streams nothing more', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  const r = rig({ kind: 'sine', capFor: () => 10 });
  const h = r.hand().claim(ev(0, 0));
  let sentAtLoop = -1;
  for (let i = 0; i < 80; i++) {
    now += 50;
    h.move(ev(50 * Math.sin(2 * Math.PI * (now - 1000) / 1000), 0));
    if (sentAtLoop < 0 && r.log.some((e) => e[0] === 'ui' && e[1] === 'loop')) sentAtLoop = r.sent.length;
  }
  assert.ok(sentAtLoop >= 0, 'the wiggle is read as a loop');
  assert.ok(r.log.some((e) => e[0] === 'say' && /^SINE \d/.test(e[1])), 'the loop\'s frequency is shown on the HUD');
  assert.equal(r.sent.length, sentAtLoop, 'no stream goes out once the wiggle is a loop');
  assert.equal(r.failures.length, 0);
});
