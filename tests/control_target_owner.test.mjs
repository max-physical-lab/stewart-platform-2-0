// Whose the Target is and whether its changes are streamed (web/control/target.js
// onTarget {adopted, sent, back}; pose.js turns them into `hosts` and onPose; sync.js
// streamed): fixed cases the random orders (control_target.test.mjs) also bound.
import assert from 'node:assert/strict';
import test from 'node:test';
import { flush, reply, world } from './control_target_world.mjs';

const P = (x) => [x, 0, 0, 0, 0, 0];

async function homeClosed() { // the mode entered, home answered
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]);
  await flush();
  w.advance(40);
  return w;
}
async function refusedTwice(w) { // refused from the last closed, then from pose 0
  reply(w.open()[0]);
  await flush();
  reply(w.open()[0]);
  await flush();
}

for (const newer of [{ adopted: true }, { sent: true }]) {
  test(`a late close of an older input after a newer ${Object.keys(newer)[0]} one takes the target, unstreamed`, async () => {
    const w = await homeClosed();
    w.T.input(P(20)); // unsure, asked
    await flush();
    w.T.input(P(10), newer); // newer: the host's own, or the drag's (the host was sent it)
    reply(w.open()[0]); // [20] closes, late
    await flush();
    assert.deepEqual(w.targets.at(-1), { g: P(20), how: { adopted: false, sent: true, back: false } });
  });
}

test('a refused target while the drag has sent something newer goes back unstreamed', async () => {
  const w = await homeClosed();
  w.T.input(P(60), { sure: true }); // the user's (stale walls), asked
  await flush();
  w.T.input(P(70), { sent: true }); // the drag's, newer (the host was sent it)
  await refusedTwice(w); // [60] refused: back to home
  assert.deepEqual(w.targets.at(-1), { g: P(0), how: { adopted: false, sent: true, back: true } });
});

test("the mode entered on the host's target: a sure input refused goes back to it as the host's, streamed", async () => {
  const w = world();
  w.T.redraw();
  await flush();
  reply(w.open()[0]); // home
  await flush();
  w.advance(40);
  w.T.input(P(10), { adopted: true });
  await flush();
  reply(w.open()[0]); // the host's [10]: the target
  await flush();
  w.T.idle();
  w.T.redraw(); // the mode again: [10] asked anew, still the host's
  w.advance(40);
  await flush();
  w.T.input(P(60), { sure: true }); // the user's, while [10] flies
  reply(w.open()[0]); // [10] closes: passed, the host's
  await flush();
  w.advance(40);
  await flush();
  await refusedTwice(w); // [60] refused
  assert.deepEqual(w.targets.at(-1), { g: P(10), how: { adopted: true, sent: false, back: true } });
});

test("the user's input on the host's own target pose changes its owner: told (hosts off, streamed)", async () => {
  const w = await homeClosed();
  w.T.input(P(10), { adopted: true });
  await flush();
  reply(w.open()[0]); // the host's [10]
  await flush();
  const n = w.targets.length;
  w.T.input(P(10), { sure: true }); // the user's, same pose (Home pressed while the host is home)
  assert.equal(w.targets.length, n + 1);
  assert.deepEqual(w.targets.at(-1), { g: P(10), how: { adopted: false, sent: false, back: false } });
});
