// More of the Target window (web/control/pose.js): the host's silence, a dragged plate, reconnects and refusals.
import assert from 'node:assert/strict';
import test from 'node:test';
import { EXTENT, HOME, J, WALLS, Z, drag, panel, tick } from './control_pose_fixture.mjs';

test('no answer from the host: said, and nothing decided', async () => {
  const { p, ranges } = panel((x) => (x[0] ? Promise.reject(Object.assign(new Error('t'), { name: 'TimeoutError' })) : { ok: true, joints: J }));
  await tick();
  drag(ranges, 0, 3);
  await tick();
  await tick();
  assert.deepEqual(p.pose(), HOME);
  assert.match(p.root.textContent, /Couldn't check the target/);
});

test('a dragged plate (follow): its standing at once; Stream sends none of its poses (the drag does), set() leads', async () => {
  let answer;
  const { p, calls } = panel((x) => (x[0] > 5 ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  p.streaming(true); // Stream: entering it sends nothing
  p.ask();
  p.ranges(WALLS);
  assert.deepEqual(p.follow([3, 0, Z, 0, 0, 0]), { ok: true, pending: false }); // inside x's fresh wall: sure
  assert.deepEqual(p.follow([8, 0, Z + 1, 0, 0, 0]), { ok: false, pending: true }); // two axes off: the host decides
  await tick();
  answer({ ok: true, joints: J });
  await tick();
  assert.deepEqual(p.pose(), [8, 0, Z + 1, 0, 0, 0]);
  assert.equal(calls.stream.length, 0); // the drag streamed them itself
  assert.deepEqual(p.set([0, 2, Z + 1, 0, 0, 0]), { ok: false, pending: true }); // set: the user's, streamed on taking
  await tick();
  assert.deepEqual(calls.stream, [[0, 2, Z + 1, 0, 0, 0]]);
});

test('a reconnect alone (home) already forgets: the next question walks from pose 0, not an old answer', async () => {
  const { p, ranges, calls } = panel();
  await tick(); // home closed: the next question would walk from it
  drag(ranges, 1, 2);
  await tick();
  assert.ok(calls.asked.at(-1).from); // walked from home's answer
  p.home(HOME);
  drag(ranges, 1, 4);
  await tick();
  assert.equal(calls.asked.at(-1).from, undefined); // that session's answers are gone
});

test('the walls reply is read as whose the target was when they were asked (askedHosts), not whose it is now', async () => {
  const { p, ranges } = panel();
  await tick();
  const held = [-0.0021, 0.0155, -30.5726, -0.0021, 0.0023, 32.1367];
  p.adopt(held);
  await tick(); // the host's
  p.ask(); // asked as the host's
  ranges[5].value = '33';
  ranges[5].dispatchEvent(new Event('input')); // the user's now (closes), no new ask yet
  await tick();
  p.ranges({ pose: held, refused: 'L1 R1 limit' }); // the reply to the ask above
  assert.doesNotMatch(p.root.textContent, /Out of reach/, 'a refusal of the target the host was asked for is no mistake of the operator');
});

test('a pose the host refused: neither the target nor pending when it comes again (follow or set)', async () => {
  const { p } = panel((x) => (x[0] > 5 ? { ok: false, failed: [1], why: null } : { ok: true, joints: J }));
  await tick();
  assert.deepEqual(p.follow([8, 0, Z + 1, 0, 0, 0]), { ok: false, pending: true });
  await tick();
  await tick(); // refused (from home, then from pose 0)
  assert.deepEqual(p.follow([8, 0, Z + 1, 0, 0, 0]), { ok: false, pending: false });
  assert.deepEqual(p.set([8, 0, Z + 1, 0, 0, 0]), { ok: false, pending: false });
  assert.deepEqual(p.pose(), HOME);
});

test("a sure target refused after a host's own: back to it, streamed again (the host was sent the refused one)", async () => {
  const { p, ranges, calls } = panel((x) => (x[0] > 5 ? { ok: false, failed: [1], why: null } : { ok: true, joints: J }));
  await tick();
  p.streaming(true);
  p.ask();
  p.ranges(WALLS);
  p.adopt([2, 0, Z, 0, 0, 0]); // the host's own target
  await tick(); // closes: the target, the host's
  assert.equal(calls.stream.length, 0); // the host's own: not sent
  drag(ranges, 0, 8); // sure (stale walls): the user's, streamed at once
  assert.deepEqual(calls.stream.at(-1), [8, 0, Z, 0, 0, 0]);
  await tick();
  await tick(); // refused from [2] and from pose 0: back to [2]
  assert.deepEqual(p.pose(), [2, 0, Z, 0, 0, 0]);
  assert.deepEqual(calls.stream.at(-1), [2, 0, Z, 0, 0, 0]); // streamed: the host is going to [8]
  assert.deepEqual(calls.pose.at(-1), [[2, 0, Z, 0, 0, 0], true]); // the host's pose again (hosts)
  assert.deepEqual(p.follow([8, 0, Z, 0, 0, 0]), { ok: false, pending: false }); // that input again: not the target
});
