// Collision engine on the built twin (run `npm run build` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeCollider } from '../web/collide/engine.js';
import { legSignature, makeLimits, sweptState } from '../web/collide/limits.js';
import { compose } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';
import { cadState, poseState } from '../web/kin/placement.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const C = makeCollider(scene);
const { rig } = scene;
const shift = (T, d) => compose({ R: [1, 0, 0, 0, 1, 0, 0, 0, 1], t: d }, T);

test('the CAD file as modeled is collision-free (designed interfaces excluded)', () => {
  assert.deepEqual(C.check(cadState(rig)).collisions, []);
});

test('an intruding body is reported by part name, kind and contact segments', () => {
  const st = cadState(rig);
  const ids = rig.legs[1].bodies.rod_yoke;
  const g0 = rig.legs[0].upper, g1 = rig.legs[1].upper;
  const T = shift(st.place.get(ids[0]), [g0[0] - g1[0], g0[1] - g1[1], g0[2] - g1[2]]);
  for (const id of ids) st.place.set(id, T);
  const hits = C.check(st).collisions.filter((c) => c.kind === 'leg-leg');
  assert.ok(hits.some((c) => /leg_0\//.test(c.a + c.b) && /leg_1\/rod_yoke\//.test(c.a + c.b)));
  assert.ok(hits.every((c) => c.count > 0 && c.segs.length > 0 && c.segs[0].length === 6));
});

test('clearance reports closest points on both parts, |pa - pb| = d', () => {
  const r = makePlatform(rig).solve([5, 3, 10, 4, -3, 6]);
  const { near } = C.check(poseState(rig, r), { margin: 3 });
  assert.ok(near.length > 0);
  for (const n of near) assert.ok(Math.abs(Math.hypot(...n.pa.map((x, i) => x - n.pb[i])) - n.d) < 1e-6);
});

test('joint ranges: a joint past its swept limit is reported with its culprits', () => {
  const table = rig.legs.map(() => rig.chain.map((joint) => ({ joint, min: null, max: null })));
  table[2][4].max = { q: 10, a: 'x', b: 'y' };
  const L = makeLimits({ signature: legSignature(rig), table }, rig);
  const q = rig.legs.map(() => rig.chain.map(() => 0));
  assert.deepEqual(L.violations(q), []);
  q[2][4] = 0.2; // rad > 10°
  const [v] = L.violations(q);
  assert.equal(v.kind, 'joint');
  assert.equal(v.leg, 2);
  assert.equal(v.joint, 'R2');
  assert.equal(v.a, 'x');
});

test('a stale joint-limit table is refused', () => {
  const table = rig.legs.map(() => rig.chain.map((joint) => ({ joint, min: null, max: null })));
  assert.throws(() => makeLimits({ signature: 'deadbeef', table }, rig), /npm run limits/);
});

test('non-adjacent bodies are not exempted: R2 swung to 112° drives rod_yoke into the mount', () => {
  const hits = C.check(sweptState(rig, 0, rig.chain.indexOf('R2'), 112)).collisions;
  assert.ok(hits.some((c) => /leg_0\/mount\//.test(c.a + c.b) && /leg_0\/rod_yoke\//.test(c.a + c.b)));
});
