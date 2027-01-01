// A hand's press whose message the row refuses (a NaN point or a NaN level): the press's refusal goes to the card (ctx.failed, which
// cancels the gesture as web/control/disturb/view.js does), no throw leaves a pointer handler, and nothing is sent after the refusal: not a move's stream,
// not the beat's repeat (gesture.js: startDrag, stopStream). A send the link refuses (it returns false: down) is a refusal the same
// way, and a release whose end or hit is refused keeps its refusal on the line (the say of the release is said before the sends).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { ev, rig as makeRig } from './gesture_rig.mjs';

install();
useVerbRows(); // the page's rows: a message is built from them
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');
const { cmd, NOT_CONNECTED } = await import('../web/control/proto/cmd.js');

const rig = (o) => makeRig(attachGesture, { action: 'drag', ...o });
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

// a release whose send is refused keeps its refusal on the line: the line the release says is cleared before its sends, never after
test('a release whose stream end the row refuses keeps the refusal on the line', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  const real = cmd.build;
  t.mock.method(cmd, 'build', (verb, action, body) => { if (body?.end) throw new Error('the release is refused'); return real.call(cmd, verb, action, body); });
  const r = rig({});
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0));
  now += 100; h.move(ev(60, 0));
  now += 100; h.up(ev(60, 0));
  assert.equal(r.failures.length, 1, 'the release is refused once');
  assert.equal(r.screen.line, 'Value out of range', 'the refusal stays on the line');
});

test('a hit the row refuses (a NaN point) keeps the refusal on the line and sends nothing', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = rig({ action: 'hit', xy: [NaN, 0] });
  const h = r.hand().claim(ev(0, 0));
  assert.doesNotThrow(() => h.up(ev(0, 0)));
  assert.equal(r.failures.length, 1);
  assert.deepEqual(r.sent, []);
  assert.notEqual(r.screen.line, null, 'the refusal is on the line');
});

// link.send answers false (down): the press is refused the same way as a row's refusal, at each place a send can be the press's
test('a stream the link refuses mid-drag ends the press: no live line or drag phase follows', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  let down = false;
  const r = rig({ sendOk: (m) => !(down && m.action === 'stream') });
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
});

test('a start the link refuses ends the press: no stream or beat follows', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = rig({ sendOk: (m) => m.action !== 'disturb' }); // the start is refused
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  assert.equal(r.failures.length, 1);
  assert.doesNotThrow(() => { h.move(ev(70, 0)); h.up(ev(70, 0)); t.mock.timers.tick(1000); });
  assert.equal(r.failures.length, 1, 'no further refusal: the press is gone');
  assert.equal(r.sent.length, 1, 'only the refused start was attempted');
});

test('a stream end the link refuses is the refusal on the line', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let now = 1000;
  t.mock.method(performance, 'now', () => now);
  const r = rig({ sendOk: (m) => !isEnd(m) });
  const h = r.hand().claim(ev(0, 0));
  now += 100; h.move(ev(50, 0));
  now += 100; h.move(ev(60, 0));
  now += 100; h.up(ev(60, 0));
  assert.equal(r.failures.length, 1, 'the end refused by the link');
  assert.equal(r.screen.line, NOT_CONNECTED, 'the refusal is on the line');
});

test('a rotate carries no point: a NaN press point does not refuse it', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = rig({ action: 'rotate', xy: [NaN, 0] });
  const h = r.hand().claim(ev(0, 0));
  assert.doesNotThrow(() => h.move(ev(0, 50)));
  assert.equal(r.failures.length, 0, 'a rotate has no point: its start is fine');
  assert.equal(r.sent[0].kind, 'rotate');
});
