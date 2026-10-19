// The Target ghost (web/control/ghost.js) on a synthetic rig, the host's
// /api/place faked: the plate is drawn at once from the pose, the legs from
// the host's joints; a sure pose's legs trail, an unsure one's hide; a
// refusal (or no answer) puts the plate back on the target and holds it there.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three';
import { makeGhost } from '../web/control/ghost.js';
import { chain } from '../web/kin/placement.js';

globalThis.document = { documentElement: {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });

const I = { R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], t: [0, 0, 0] };
const BODIES = ['crank', 'crank_yoke', 'rod', 'rod_yoke', 'fork', 'mount'];
const rig = {
  frame: ['f'], bodies: BODIES, platform: { ids: ['p'], center: [0, 0, 100], home: I },
  legs: [0, 1, 2, 3, 4, 5].map((i) => ({
    joints: BODIES.map((b, k) => ({ point: [10 * i, k, 0], dir: [k % 2, 1 - (k % 2), 0] })),
    bodies: Object.fromEntries(BODIES.map((b) => [b, [`l${i}${b}`]])), mount: I })),
};

// the host: each question waits until the test answers it
function host() {
  const asked = [];
  globalThis.fetch = (url, opts) => new Promise((resolve, reject) => {
    asked.push({ body: JSON.parse(opts.body), answer: (a) => resolve({ ok: true, json: async () => a }), fail: reject });
  });
  return asked;
}

function ghost() {
  const scene = new THREE.Scene(), byId = new Map();
  for (const id of [...rig.platform.ids, ...rig.legs.flatMap((g) => BODIES.map((b) => g.bodies[b][0]))]) {
    byId.set(id, { geometry: new THREE.BoxGeometry(1, 1, 1) });
  }
  const g = makeGhost({ v: { THREE, scene, render: () => {}, stage: { watchTheme: () => {} } }, rig, parts: { byId } });
  const root = scene.getObjectByName('ghost'), legs = scene.getObjectByName('ghost-legs');
  const plate = root.children.find((c) => c.isMesh); // the platform: the first body
  return { g, legs, at: () => [plate.matrix.elements[12], plate.matrix.elements[13], plate.matrix.elements[14]],
    crank0: () => legs.children[0].matrix.elements.slice() };
}

const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
async function until(f) { for (let i = 0; i < 100 && !f(); i++) await tick(5); assert.ok(f()); }
const P = (x) => [x, 0, 0, 0, 0, 0];
const J = (a) => rig.legs.map(() => [a, 0, 0, 0, 0, 0]);
const crankAt = (a) => { const { R, t } = chain(rig.legs[0], J(a)[0])[0]; return [R[0], R[3], R[6], 0, R[1], R[4], R[7], 0, R[2], R[5], R[8], 0, t[0], t[1], t[2], 1]; };

test('a sure pose: the plate at once, the legs trail until the host answers', async () => {
  const asked = host(), { g, legs, at, crank0 } = ghost();
  const a1 = g.setPose(P(5), true);
  assert.deepEqual(at(), [5, 0, 0]); // drawn before any answer
  assert.ok(legs.visible);
  await until(() => asked.length === 1);
  assert.deepEqual(asked[0].body, { pose: P(5) });
  asked[0].answer({ ok: true, joints: J(0.2), failed: [], why: null });
  assert.equal((await a1).ok, true);
  assert.deepEqual(crank0().map((x) => +x.toFixed(9)), crankAt(0.2).map((x) => +x.toFixed(9)));
  g.setPose(P(7), true); // the next is walked from that answer
  await until(() => asked.length === 2);
  assert.deepEqual(asked[1].body.from, { pose: P(5), joints: J(0.2) });
});

test('an unsure pose hides the legs; a refusal puts the plate back on the target and holds it', async () => {
  const asked = host(), { g, legs, at } = ghost();
  // answer the next question for pose x (each refused one is asked again from pose 0: answer that too)
  const answer = async (x, a) => {
    const open = () => asked.find((q) => !q.done && q.body.pose[0] === x);
    await until(open);
    const q = open();
    q.done = true;
    q.answer(a);
    await tick();
  };
  const NO = { ok: false, joints: J(0.2), failed: [2], why: 'leg 2 out of reach on the way' };
  g.setPose(P(5), true);
  await answer(5, { ok: true, joints: J(0.2) });
  await tick(40);
  const a2 = g.setPose(P(40), false);
  assert.deepEqual(at(), [40, 0, 0]);
  assert.ok(!legs.visible); // nobody has closed this pose yet
  await answer(40, NO);
  await answer(40, NO); // from pose 0
  assert.equal((await a2).ok, false);
  assert.deepEqual(at(), [5, 0, 0]); // back on the target, whole
  assert.ok(legs.visible);
  g.setPose(P(50), false); // further past: held, no flicker
  assert.deepEqual(at(), [5, 0, 0]);
  await answer(50, NO);
  await answer(50, NO);
  g.setPose(P(20), false);
  assert.deepEqual(at(), [5, 0, 0]);
  await answer(20, { ok: true, joints: J(0.1) }); // the latest closes: drawn there
  assert.deepEqual(at(), [20, 0, 0]);
  assert.ok(legs.visible);
});

test("the host's target (place) overtakes a slider question: its answer resolves null, not drawn", async () => {
  const asked = host(), { g, at } = ghost();
  const a = g.setPose(P(9), true);
  await until(() => asked.length === 1);
  g.place(P(3), J(0.05));
  assert.deepEqual(at(), [3, 0, 0]);
  asked[0].answer({ ok: true, joints: J(0.3) });
  assert.equal(await a, null);
  assert.deepEqual(at(), [3, 0, 0]);
});

// the next open question for pose x: answered (a) or failed (an Error)
async function reply(asked, x, a) {
  const open = () => asked.find((q) => !q.done && q.body.pose[0] === x);
  await until(open);
  const q = open();
  q.done = true;
  if (a instanceof Error) q.fail(a); else q.answer(a);
  await tick();
}
const NO = { ok: false, joints: J(0), failed: [1], why: 'leg 1 out of reach on the way' };
const timeout = () => Object.assign(new Error('signal timed out'), { name: 'TimeoutError' });

test('a sure pose the host refuses after all: back on the last that closed, plate and legs together', async () => {
  const asked = host(), { g, legs, at, crank0 } = ghost();
  g.setPose(P(5), true);
  await reply(asked, 5, { ok: true, joints: J(0.2) });
  await tick(40);
  const a = g.setPose(P(8), true);
  await reply(asked, 8, NO);
  await reply(asked, 8, NO); // from pose 0
  assert.equal((await a).ok, false);
  assert.deepEqual(at(), [5, 0, 0]);
  assert.ok(legs.visible);
  assert.deepEqual(crank0().map((x) => +x.toFixed(9)), crankAt(0.2).map((x) => +x.toFixed(9)));
});

test('a sure target the pacer replaced, then a refusal: the plate on it, its legs asked for', async () => {
  const asked = host(), { g, legs, at, crank0 } = ghost();
  g.setPose(P(5), true);
  await reply(asked, 5, { ok: true, joints: J(0.2) });
  g.setPose(P(7), true); // within the gap: waits ...
  g.setPose(P(40), false); // ... and is replaced before it is asked
  await reply(asked, 40, NO);
  await reply(asked, 40, NO);
  assert.deepEqual(at(), [7, 0, 0]); // the target (pose.js good)
  assert.ok(legs.visible); // trailing while P7 is asked
  await reply(asked, 7, { ok: true, joints: J(0.4) });
  assert.deepEqual(at(), [7, 0, 0]);
  assert.deepEqual(crank0().map((x) => +x.toFixed(9)), crankAt(0.4).map((x) => +x.toFixed(9)));
  assert.ok(legs.visible);
});

test('no answer in time for an unsure pose: shown as one (back on the target, the reason resolved)', async () => {
  const asked = host(), { g, legs, at } = ghost();
  g.setPose(P(5), true);
  await reply(asked, 5, { ok: true, joints: J(0.2) });
  await tick(40);
  const a = g.setPose(P(30), false);
  await reply(asked, 30, timeout());
  const r = await a;
  assert.equal(r.ok, false);
  assert.equal(r.error, 'no answer in time');
  assert.deepEqual(at(), [5, 0, 0]);
  assert.ok(legs.visible);
});
