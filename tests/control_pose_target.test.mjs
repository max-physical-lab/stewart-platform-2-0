// The Target window (web/control/pose.js) as its callers see target.js:
// set()/follow() standing, a dragged plate's changes not streamed again
// (sent), a reconnect forgetting answers, whose the walls reply is read as,
// and a revert streamed when the refused target was the page's to stream.
import assert from 'node:assert/strict';
import test from 'node:test';
import { HOME, J, WALLS, drag, panel, tick } from './control_pose_world.mjs';

test('a dragged plate (follow): its standing at once, and its target changes marked sent (the drag streams itself)', async () => {
  let answer;
  const { p, calls } = panel((x) => (x[0] > 5 ? new Promise((r) => { answer = r; }) : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  assert.deepEqual(p.follow([3, 0, 30, 0, 0, 0]), { ok: true, pending: false }); // inside x's fresh wall: sure
  assert.deepEqual(calls.pose.at(-1), [[3, 0, 30, 0, 0, 0], false, true]);
  assert.deepEqual(p.follow([8, 0, 31, 0, 0, 0]), { ok: false, pending: true }); // two axes off: the host decides
  await tick();
  answer({ ok: true, joints: J });
  await tick();
  assert.deepEqual(calls.pose.at(-1), [[8, 0, 31, 0, 0, 0], false, true]); // taken later: still not streamed again
  assert.deepEqual(p.set([0, 2, 31, 0, 0, 0]), { ok: false, pending: true }); // set: the user's, streamed on taking
  await tick();
  assert.deepEqual(calls.pose.at(-1), [[0, 2, 31, 0, 0, 0], false, false]);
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
  const rest = [-0.0021, 0.0155, -30.5726, -0.0021, 0.0023, 32.1367];
  p.adopt(rest);
  await tick(); // the host's
  p.ask(); // asked as the host's
  ranges[5].value = '33';
  ranges[5].dispatch('input'); // the user's now (closes), no new ask yet
  await tick();
  p.ranges({ pose: rest, refused: 'L1 R1 limit' }); // the reply to the ask above
  assert.match(p.root.textContent, /outside the motion space: the platform rests here/);
});

test('a pose the host refused: neither the target nor pending when it comes again (follow or set)', async () => {
  const { p } = panel((x) => (x[0] > 5 ? { ok: false, failed: [1], why: null } : { ok: true, joints: J }));
  await tick();
  assert.deepEqual(p.follow([8, 0, 31, 0, 0, 0]), { ok: false, pending: true });
  await tick();
  await tick(); // refused (from home, then from pose 0)
  assert.deepEqual(p.follow([8, 0, 31, 0, 0, 0]), { ok: false, pending: false });
  assert.deepEqual(p.set([8, 0, 31, 0, 0, 0]), { ok: false, pending: false });
  assert.deepEqual(p.pose(), HOME);
});

test("a sure target refused after a host's own: back to it, streamed again (the host was sent the refused one)", async () => {
  const { p, ranges, calls } = panel((x) => (x[0] > 5 ? { ok: false, failed: [1], why: null } : { ok: true, joints: J }));
  await tick();
  p.ask();
  p.ranges(WALLS);
  p.adopt([2, 0, 30, 0, 0, 0]); // the host's own target
  await tick(); // closes: the target, the host's
  drag(ranges, 0, 8); // sure (stale walls): the user's, streamed at once
  assert.deepEqual(calls.pose.at(-1), [[8, 0, 30, 0, 0, 0], false, false]);
  await tick();
  await tick(); // refused from [2] and from pose 0: back to [2]
  assert.deepEqual(p.pose(), [2, 0, 30, 0, 0, 0]);
  assert.deepEqual(calls.pose.at(-1), [[2, 0, 30, 0, 0, 0], false, false]); // streamed: the host is going to [8]
  assert.deepEqual(p.follow([8, 0, 30, 0, 0, 0]), { ok: false, pending: false }); // that input again: not the target
});
