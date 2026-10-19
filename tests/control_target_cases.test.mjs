// The Target's decisions (web/control/target.js) in fixed cases the random
// orders (control_target.test.mjs) reach rarely: no answer on a sure pose, a
// replaced question, question()'s tries, back on the closed target, a revert
// while the input is the host's own, a late refusal of an overtaken input.
import assert from 'node:assert/strict';
import test from 'node:test';
import { question } from '../web/control/target.js';
import { J, flush, legsOf, reply, timeout, world } from './control_target_world.mjs';

test('a sure pose that gets no answer leaves no legs up and says so; the next input is asked', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home closes
  await flush();
  w.advance(40);
  w.T.input([20, 0, 0, 0, 0, 0], { sure: true });
  await flush();
  w.advance(40);
  await flush();
  reply(w.open()[0], 'timeout');
  await flush();
  assert.equal(w.shown.legs, null);
  assert.match(w.note, /did not answer: none in 5 s/);
  w.T.input([21, 0, 0, 0, 0, 0], { sure: true });
  w.advance(40);
  await flush();
  reply(w.open()[0]);
  await flush();
  assert.equal(legsOf(w.shown.legs), '21,0');
  assert.equal(w.note, '');
});

test('a question replaced before it is asked is asked once the shown pose needs it', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  w.T.input([10, 0, 0, 0, 0, 0], { sure: true }); // home still in flight: waits
  w.T.input([60, 0, 0, 0, 0, 0]); // replaces it, unsure
  reply(w.open()[0]); // home
  await flush();
  w.advance(40);
  await flush();
  reply(w.open()[0]); // 60: refused from home (the target passed through it) …
  await flush();
  reply(w.open()[0]); // … and from pose 0
  await flush();
  assert.deepEqual(w.shown.plate, [10, 0, 0, 0, 0, 0]); // the target, sure, never asked: asked now
  w.advance(40);
  await flush();
  assert.equal(w.open()[0].body.pose[0], 10);
  reply(w.open()[0]);
  await flush();
  assert.equal(legsOf(w.shown.legs), '10,0');
});

test('question(): no answer is never a refusal; a refusal stays one when the try from pose 0 gets none', async () => {
  const from = { pose: [1, 0, 0, 0, 0, 0], joints: J([1, 0]) };
  const seq = (...xs) => { let i = 0; return () => { const x = xs[i++]; return x instanceof Error ? Promise.reject(x) : Promise.resolve(x); }; };
  const NO = { ok: false, failed: [2], why: 'w' };
  assert.deepEqual(await question(seq(timeout()), [5], from), { noAnswer: true, error: 'none in 5 s' });
  assert.deepEqual(await question(seq(NO, timeout()), [5], from), { refused: true, failed: [2], why: 'w' });
  assert.deepEqual(await question(seq(NO, { ok: true, joints: 'q' }), [5], from), { ok: true, joints: 'q' });
  assert.deepEqual(await question(seq(NO), [5], null), { refused: true, failed: [2], why: 'w' });
});

test('back on the target that closed: its legs at once, nothing asked; the next in-reach input is not held', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home closes
  await flush();
  w.advance(40);
  w.T.input([60, 0, 0, 0, 0, 0]); // past the reach
  await flush();
  reply(w.open()[0]); // refused from home
  await flush();
  reply(w.open()[0]); // and from pose 0
  await flush();
  assert.match(w.note, /unreachable/);
  w.advance(40);
  w.T.input([0, 0, 0, 0, 0, 0]); // back on the target
  await flush();
  assert.equal(w.open().length, 0); // its verdict is known
  assert.equal(legsOf(w.shown.legs), '0,0');
  assert.equal(w.note, '');
  w.T.input([5, 0, 0, 0, 0, 0]); // unsure, in reach: followed at once
  assert.deepEqual(w.shown.plate, [5, 0, 0, 0, 0, 0]);
});

test("a target refused while the input is the host's own goes back unsent, as whose that pose was", async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home closes
  await flush();
  w.advance(40);
  w.T.input([60, 0, 0, 0, 0, 0], { sure: true }); // sure (stale walls): the target at once
  await flush();
  w.T.input([10, 0, 0, 0, 0, 0], { adopted: true }); // the host's own target, while [60] is asked
  reply(w.open()[0], 'wrong'); // [60] refused from home …
  await flush();
  reply(w.open()[0], 'wrong'); // … and from pose 0: back to home
  await flush();
  // home was the user's (the mode's redraw): hosts off; not streamed: the input is the host's own
  assert.deepEqual(w.targets.at(-1), { g: [0, 0, 0, 0, 0, 0], how: { adopted: false, sent: true, back: true } });
});

test('a late refusal of an overtaken input does not move the plate off the newer one', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]);
  await flush();
  w.advance(40);
  w.T.input([60, 0, 0, 0, 0, 0]);
  await flush(); // [60] in flight
  w.T.input([40, 0, 0, 0, 0, 0]); // drawn at once (nothing refused yet)
  assert.deepEqual(w.shown.plate, [40, 0, 0, 0, 0, 0]);
  reply(w.open()[0]); // [60] refused from home
  await flush();
  reply(w.open()[0]); // and from pose 0
  await flush();
  assert.deepEqual(w.shown.plate, [40, 0, 0, 0, 0, 0]); // still the newer input
  assert.equal(w.note, ''); // [60]'s verdict is not the latest input's
});

test('a sure drag: the legs trail by one answer, the next question walks from it (never frozen at the start)', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home closes
  await flush();
  w.advance(40);
  w.T.input([1, 0, 0, 0, 0, 0], { sure: true });
  await flush();
  reply(w.open()[0]);
  await flush();
  for (let x = 2; x <= 16; x += 2) { // each pose asked, then overtaken by the next before its answer
    w.advance(40);
    w.T.input([x, 0, 0, 0, 0, 0], { sure: true }); // asked at once (the gap has passed)
    await flush();
    assert.equal(legsOf(w.shown.legs), `${x - 1},0`); // the last answer's, under plate x
    assert.equal(w.open()[0].body.from.pose[0], x - 1 > 0 ? x - 1 : 0); // walked from the pose the target passed
    w.T.input([x + 1, 0, 0, 0, 0, 0], { sure: true });
    reply(w.open()[0]); // x closes: overtaken, but the target was there
    await flush();
    assert.equal(legsOf(w.shown.legs), `${x},0`);
    w.advance(40);
    await flush();
    reply(w.open()[0]); // x + 1
    await flush();
  }
  assert.equal(legsOf(w.shown.legs), '17,0');
});

test("a sure input while the mode's first question flies: its refusal goes back to home, not left on it", async () => {
  const w = world();
  w.T.redraw(); // home asked
  await flush();
  w.T.input([60, 0, 0, 0, 0, 0], { sure: true }); // stale walls: taken at once
  reply(w.open()[0]); // home closes: the target passed through it
  await flush();
  w.advance(40);
  await flush();
  reply(w.open()[0]); // [60] refused from home …
  await flush();
  reply(w.open()[0]); // … and from pose 0
  await flush();
  assert.deepEqual(w.T.target(), [0, 0, 0, 0, 0, 0]);
  assert.equal(legsOf(w.shown.legs), '0,0');
});

test('after a revert the same input again is not the target: its standing says so', async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home closes
  await flush();
  w.advance(40);
  assert.deepEqual(w.T.input([60, 0, 0, 0, 0, 0], { sure: true }), { ok: true, pending: false }); // stale walls
  await flush();
  reply(w.open()[0]); // refused from home …
  await flush();
  reply(w.open()[0]); // … and from pose 0: back to home
  await flush();
  assert.deepEqual(w.T.target(), [0, 0, 0, 0, 0, 0]);
  assert.deepEqual(w.T.input([60, 0, 0, 0, 0, 0], { sure: true }), { ok: false, pending: false }); // known refused
  assert.deepEqual(w.T.input([60, 0, 0, 0, 0, 0]), { ok: false, pending: false });
});

test("a revert to the host's own pose: owned by the host (hosts), streamed (the refused target was the user's)", async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home
  await flush();
  w.advance(40);
  w.T.input([10, 0, 0, 0, 0, 0], { adopted: true }); // the host's own target
  await flush();
  reply(w.open()[0]); // closes: the target, the host's
  await flush();
  w.advance(40);
  w.T.input([60, 0, 0, 0, 0, 0], { sure: true }); // the user's, stale walls
  await flush();
  reply(w.open()[0]); // refused from [10] …
  await flush();
  reply(w.open()[0]); // … and from pose 0
  await flush();
  // the host walks toward [60] (streamed): the revert must be sent, though [10] was the host's
  assert.deepEqual(w.targets.at(-1), { g: [10, 0, 0, 0, 0, 0], how: { adopted: true, sent: false, back: true } });
});

test("a pose the user took over from the host's question is the user's when the target goes back to it", async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home
  await flush();
  w.advance(40);
  w.T.input([10, 0, 0, 0, 0, 0], { adopted: true }); // the host's own, asked
  await flush();
  w.T.input([10, 0, 0, 0, 0, 0], { sure: true }); // the user's, same pose: the target at once
  reply(w.open()[0]); // the host's question closes: [10] passed, owned as the target is (the user's)
  await flush();
  w.advance(40);
  await flush();
  reply(w.open()[0], 'timeout'); // the user's [10] asked in turn: no answer (lastOk stays the host's question's)
  await flush();
  w.advance(40);
  w.T.input([60, 0, 0, 0, 0, 0], { sure: true }); // stale walls
  await flush();
  reply(w.open()[0]); // refused from [10] …
  await flush();
  reply(w.open()[0]); // … and from pose 0
  await flush();
  assert.deepEqual(w.targets.at(-1), { g: [10, 0, 0, 0, 0, 0], how: { adopted: false, sent: false, back: true } });
});
