// web/control/disturb/gesture.js on the happy path: each action's press, drag and release sends the host commands the mapping names
// (a hit an impulse on release, linear in the hold; a drag a stream, its level and its end; a rotate the same about the centre; a hit
// or a drag on the ball; a cancel the stream's end). The rig is gesture_rig.mjs.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { ev, rig } from './gesture_rig.mjs';

install();
useVerbRows();
globalThis.requestAnimationFrame ??= () => 0;
globalThis.cancelAnimationFrame ??= () => {};
globalThis.document.addEventListener ??= () => {};
const { attachGesture } = await import('../web/control/disturb/gesture.js');
const { impulseOf } = await import('../web/control/disturb/gmodel.js');

const R = (o) => rig(attachGesture, o);
const streams = (sent) => sent.filter((m) => m.action === 'stream' && !m.end);
const isEnd = (m) => m.action === 'stream' && m.end === true;
const shape = (sent) => sent.map((m) => (m.action === 'disturb' ? m.kind : m.end ? 'end' : 'vec'));

test('a hit (no drag): one impulse, down onto the plate, its size the charge’s impulse at the release; nothing streams', () => {
  const r = R({ action: 'hit' });
  const clock = performance.now;
  let t = 1000;
  performance.now = () => t;
  try {
    const h = r.hand().claim(ev(0, 0));
    t += 500; // held half a second
    h.up(ev(0, 0));
  } finally { performance.now = clock; }
  assert.equal(r.sent.length, 1);
  assert.deepEqual([r.sent[0].kind, r.sent[0].target, r.sent[0].dir, r.sent[0].point], ['hit', 'plate', [0, 0, -1], [0, 0]]);
  assert.equal(r.sent[0].size, impulseOf(500, 10), 'the cap is 10');
  assert.equal(streams(r.sent).length, 0);
});

test('a hit on the ball: the impulse along the way the picker says (away from the hand), no plate point', () => {
  const r = R({ action: 'hit', key: 'ball' });
  const h = r.hand().claim(ev(0, 0));
  h.up(ev(0, 0));
  assert.deepEqual([r.sent[0].kind, r.sent[0].target, r.sent[0].dir, 'point' in r.sent[0]], ['hit', 'ball', [1, 0, 0], false]);
});

test('a hit sent where the cap is 0 % sends nothing', () => {
  const r = R({ action: 'hit', pct: 0 });
  r.hand().claim(ev(0, 0)).up(ev(0, 0));
  assert.deepEqual(r.sent, []);
});

test('a drag past the threshold: the stream starts at the press point, streams its level, its end is sent on release', () => {
  const r = R({ action: 'drag' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  h.up(ev(50, 0));
  assert.deepEqual(shape(r.sent), ['drag', 'vec', 'end']);
  assert.deepEqual(r.sent[0].point, [0, 0]);
  assert.deepEqual(r.sent[1].vec, [5, 0, 0], 'the level: the drag over the radius (0.5) times the cap (10), along the drag');
});

test('a drag on the ball starts a ball stream with no point', () => {
  const r = R({ action: 'drag', key: 'ball' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  h.up(ev(50, 0));
  assert.deepEqual([r.sent[0].kind, r.sent[0].target, 'point' in r.sent[0]], ['drag', 'ball', false]);
});

test('a rotate: the stream starts with no point, its level is the torque about +z of the sweep, its end on release', () => {
  const r = R({ action: 'rotate' });
  const h = r.hand().claim(ev(0, 0)); // the press at the centre: the angle 0
  h.move(ev(0, 50)); // a quarter turn
  h.up(ev(0, 50));
  assert.deepEqual(shape(r.sent), ['rotate', 'vec', 'end']);
  assert.deepEqual(r.sent[1].vec, [0, 0, 1], 'a quarter turn is the full cap (1 N·m)');
  const back = R({ action: 'rotate' });
  const hb = back.hand().claim(ev(0, 0));
  hb.move(ev(0, -50));
  hb.up(ev(0, -50));
  assert.deepEqual(back.sent[1].vec, [0, 0, -1]);
});

test('a drag held still repeats its level on a beat; the release sends the end and the beat stops', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const r = R({ action: 'drag' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  const n = streams(r.sent).length;
  t.mock.timers.tick(600);
  assert.equal(streams(r.sent).length - n, 3, 'three beats of 200 ms');
  h.up(ev(50, 0));
  const after = r.sent.length;
  t.mock.timers.tick(1000);
  assert.equal(r.sent.length, after, 'nothing after the release');
  assert.equal(r.sent.filter(isEnd).length, 1);
});

test('a cancel in the middle of a drag ends the stream (its end is sent) and sends nothing else', () => {
  const r = R({ action: 'drag' });
  const h = r.hand().claim(ev(0, 0));
  h.move(ev(50, 0));
  r.sent.length = 0;
  h.cancel();
  assert.equal(r.sent.filter(isEnd).length, 1);
  assert.equal(r.sent.some((m) => m.action === 'disturb'), false);
});
