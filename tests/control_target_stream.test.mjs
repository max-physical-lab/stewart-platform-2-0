// Stream's sends and whose the Target is (web/control/target.js: tell() and
// onTarget {adopted, back}): fixed cases the random orders
// (control_target.test.mjs) also bound. The page leads while the target's input
// is newer than the newest the host had (adopted: its own; sent: the drag's;
// the mode entered); leading, it streams the target once.
import assert from 'node:assert/strict';
import test from 'node:test';
import { flush, reply, world } from './control_target_world.mjs';

const P = (x) => [x, 0, 0, 0, 0, 0];

async function streaming() { // Stream entered (nothing sent), home answered
  const w = world();
  w.T.redraw();
  w.T.streaming(true);
  await flush();
  reply(w.open()[0]);
  await flush();
  w.advance(40);
  assert.equal(w.streams.length, 0);
  return w;
}
async function refusedTwice(w) { // refused from the last closed, then from pose 0
  reply(w.open()[0]);
  await flush();
  reply(w.open()[0]);
  await flush();
}

for (const mid of [{ adopted: true }, { sent: true }]) {
  const k = Object.keys(mid)[0];
  test(`a late close after a newer ${k} input is not streamed; the user back on it is`, async () => {
    const w = await streaming();
    w.T.input(P(20)); // unsure, asked
    await flush();
    w.T.input(P(10), mid); // the host has [10] (its own, or the drag sent it)
    reply(w.open()[0]); // [20] closes, late: the target, but older than [10]
    await flush();
    assert.deepEqual(w.T.target(), P(20));
    assert.deepEqual(w.streams, []);
    w.advance(40);
    w.T.input(P(20), { sure: true }); // the user's, on the target: leads, the host is told
    await flush();
    assert.deepEqual(w.streams, [P(20)]);
  });

  test(`a late close between a ${k} input and the user's newer one streams nothing older than it`, async () => {
    const w = await streaming();
    w.T.input(P(20)); // the user's, asked
    await flush();
    w.T.input(P(10), mid);
    w.T.input(P(30)); // the user's, newer, unsure
    reply(w.open()[0]); // [20] closes, late
    await flush();
    assert.deepEqual(w.streams, []); // [20] is older than [10]
    w.advance(40);
    await flush();
    reply(w.open()[0]); // [30] closes: it leads
    await flush();
    assert.deepEqual(w.streams, [P(30)]);
  });

  test(`a revert after a newer ${k} input is not streamed; Home after it is`, async () => {
    const w = await streaming();
    w.T.input(P(60), { sure: true }); // the user's (stale walls): streamed
    await flush();
    assert.deepEqual(w.streams, [P(60)]);
    w.T.input(P(70), mid); // the host has [70]
    await refusedTwice(w); // [60] refused: back to home, but the host's newest is [70]
    assert.deepEqual(w.T.target(), P(0));
    assert.deepEqual(w.streams, [P(60)]);
    w.T.input(P(0), { sure: true }); // Home pressed: the target already, the host not told
    await flush();
    assert.deepEqual(w.streams, [P(60), P(0)]);
  });
}

test('a revert while the user leads is streamed (the host was heading to the refused pose)', async () => {
  const w = await streaming();
  w.T.input(P(60), { sure: true });
  await flush();
  await refusedTwice(w);
  assert.deepEqual(w.streams, [P(60), P(0)]);
});

test('paused: not sent, not told; a resume (retell) sends the target', async () => {
  const w = await streaming();
  w.paused = true;
  w.T.input(P(20), { sure: true });
  await flush();
  assert.deepEqual(w.streams, []);
  w.paused = false;
  w.T.retell();
  assert.deepEqual(w.streams, [P(20)]);
  w.T.retell(); // a restart: told anew
  assert.deepEqual(w.streams, [P(20), P(20)]);
});

test('leads: the mode entered and the host\'s own target do not lead; the user\'s input does, until the host has it', async () => {
  const w = await streaming();
  assert.equal(w.T.leads(), false); // entered: nothing to tell
  w.T.input(P(20), { sure: true });
  assert.equal(w.T.leads(), true); // told at once (streams) — and still the newest input the host does not have in hostN
  w.T.input(P(30), { adopted: true }); // the host's own target
  assert.equal(w.T.leads(), false);
  w.T.streaming(false);
  w.T.input(P(40), { sure: true });
  assert.equal(w.T.leads(), false); // not in Stream
});

test('a rebuilt machine (retell): a leading page tells its target again, one that does not leads nothing', async () => {
  const w = await streaming();
  w.T.input(P(20), { sure: true });
  assert.deepEqual(w.streams, [P(20)]);
  assert.ok(w.T.leads());
  w.T.retell(); // the host's machine is new: the target it was told is gone
  assert.deepEqual(w.streams, [P(20), P(20)]);
  w.T.input(P(30), { adopted: true });
  assert.equal(w.T.leads(), false);
  w.T.retell();
  assert.deepEqual(w.streams, [P(20), P(20)]); // the host's own target is what the sliders took: nothing to tell
});

test("the mode entered on the host's target: a sure input refused goes back to it as the host's, streamed", async () => {
  const w = await streaming();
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
  assert.deepEqual(w.targets.at(-1), { g: P(10), how: { adopted: true, back: true } });
  assert.deepEqual(w.streams, [P(60), P(10)]);
});

test("the user's input on the host's own target pose changes its owner: told (hosts off), streamed", async () => {
  const w = await streaming();
  w.T.input(P(10), { adopted: true });
  await flush();
  reply(w.open()[0]); // the host's [10]
  await flush();
  const n = w.targets.length;
  w.T.input(P(10), { sure: true }); // the user's, same pose (Home pressed while the host is home)
  assert.equal(w.targets.length, n + 1);
  assert.deepEqual(w.targets.at(-1), { g: P(10), how: { adopted: false, back: false } });
  assert.deepEqual(w.streams, []); // the host already heads there
});

test("the user back on a pose whose old question still flies: its close is the user's newer input, streamed", async () => {
  const w = await streaming();
  w.T.input(P(20)); // the user's, asked
  await flush();
  w.T.input(P(10), { sent: true }); // the drag: the host has [10]
  w.T.input(P(20)); // the user back on [20], newer than [10]: no new question (the old one is about it)
  w.T.input(P(30)); // and on, before the answer
  reply(w.open()[0]); // [20] closes: as the user's newer [20], so the page leads
  await flush();
  assert.deepEqual(w.T.target(), P(20));
  assert.deepEqual(w.streams, [P(20)]); // not left heading to [10] under a target of [20]
});

test("a sure input on the pose the drag sent leads (nothing new to send); a revert after it is streamed", async () => {
  const w = await streaming();
  w.T.input(P(60), { sure: true, sent: true }); // the drag's (stale walls: sure, yet past the reach)
  w.T.input(P(40)); // passing
  w.T.input(P(60), { sure: true }); // the user's own on it: the host already heads there
  assert.deepEqual(w.streams, []);
  await flush();
  await refusedTwice(w); // [60] refused: back to home, and the host, heading to [60], is told
  assert.deepEqual(w.T.target(), P(0));
  assert.deepEqual(w.streams, [P(0)]);
});
