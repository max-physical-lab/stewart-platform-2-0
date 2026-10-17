// Collision engine on the built twin (run `npm run build` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeCollider } from '../web/collide/engine.js';
import { SPLIT } from '../web/collide/mesh.js';
import { legSignature, makeLimits, sweptState } from '../web/collide/limits.js';
import { compose } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';
import { cadState, poseState } from '../web/kin/placement.js';
import { loadScene } from '../design/scene.mjs';
import { designScene } from '../design/variant.mjs';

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

test('collision meshes (part frame, split slivers) report the same pairs and clearances', () => {
  // Reference: the meshes as loaded. Contact segment counts and non-unique
  // closest points follow the tessellation and are not compared; float32
  // vertices re-expressed in the part frame move clearances by < 1e-5 mm.
  const sig = (rep) => [rep.collisions.map((c) => `${c.kind} ${c.a} ${c.b}`).sort(),
    rep.near.map((n) => `${n.kind} ${n.a} ${n.b}`).sort()];
  const gaps = (rep) => new Map(rep.near.map((n) => [`${n.a} ${n.b}`, n.d]));
  const kinds = new Set();
  const compare = (prepared, whole, states) => {
    for (const st of states) {
      const [a, b] = [prepared, whole].map((x) => x.check(st, { margin: 3 }));
      assert.deepEqual(sig(a), sig(b));
      const gb = gaps(b);
      for (const [k, d] of gaps(a)) assert.ok(Math.abs(d - gb.get(k)) < 1e-5, `${k}: ${d} vs ${gb.get(k)}`);
      for (const x of [...a.collisions, ...a.near]) kinds.add(x.kind);
    }
  };
  const posed = (r, poses) => {
    const P = makePlatform(r);
    return poses.map((pose) => {
      P.reset();
      const res = P.solve(pose);
      assert.ok(res.ok, `pose ${pose}`);
      return poseState(r, res);
    });
  };
  const whole = makeCollider({ ...scene, prepare: false });
  compare(C, whole, [cadState(rig), sweptState(rig, 0, rig.chain.indexOf('R2'), 112),
    ...posed(rig, [[0, 0, 0, 0, 0, 0], [5, 3, 10, 4, -3, 6], [0, 0, -20, 10, 0, 0], [-15, 10, 5, -6, 8, 18]])]);
  // a plate with the pairs closed up: mounts and legs of a pair touch
  const tight = designScene(scene, { r: 117.5, beta: 6 });
  compare(makeCollider(tight), makeCollider({ ...tight, prepare: false }),
    posed(tight.rig, [[0, 0, 0, 0, 0, 0], [8, -5, 6, 5, 4, -10]]));
  for (const k of ['self', 'leg-leg', 'leg-plate', 'mount-mount']) assert.ok(kinds.has(k), `no ${k} pair compared`);

  // the rod's collision mesh: the same surface, no tilted facet longer than SPLIT
  const tris = (g) => {
    const p = g.attributes.position, idx = g.index, n = idx ? idx.count : p.count, out = [];
    for (let t = 0; t < n; t += 3) {
      out.push([0, 1, 2].map((j) => { const k = idx ? idx.getX(t + j) : t + j; return [p.getX(k), p.getY(k), p.getZ(k)]; }));
    }
    return out;
  };
  const cross = ([a, b, c]) => {
    const u = b.map((x, i) => x - a[i]), v = c.map((x, i) => x - a[i]);
    return [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
  };
  const area = (g) => tris(g).reduce((s, t) => s + Math.hypot(...cross(t)) / 2, 0);
  const rod = scene.catalog.parts.find((e) => e.name === 'legs/leg_0/rod/rod').id;
  const [src, cut] = [whole, C].map((x) => x.parts.find((p) => p.id === rod).geometry);
  assert.ok(Math.abs(area(cut) - area(src)) < 1e-6 * area(src));
  const long = tris(cut).filter((t) => {
    const m = cross(t), edge = Math.max(...t.map((p, i) => Math.hypot(...p.map((x, k) => x - t[(i + 1) % 3][k]))));
    return edge > SPLIT + 1e-6 && Math.max(...m.map(Math.abs)) <= 0.9999 * Math.hypot(...m);
  });
  assert.equal(long.length, 0);
  assert.ok(tris(src).some((t) => Math.max(...t.map((p, i) => Math.hypot(...p.map((x, k) => x - t[(i + 1) % 3][k])))) > 4 * SPLIT));
});

test('a mesh without area or a non-boolean prepare is refused, not skipped', async () => {
  const { BufferGeometry, Float32BufferAttribute } = await import('three');
  assert.throws(() => makeCollider({ ...scene, prepare: 'yes' }), /prepare yes/);
  const id = scene.catalog.parts.find((e) => e.name === 'legs/leg_0/rod/rod').id;
  const flat = new BufferGeometry();
  flat.setAttribute('position', new Float32BufferAttribute([0, 0, 0, 1, 0, 0, 2, 0, 0], 3));
  const empty = new BufferGeometry().setAttribute('position', new Float32BufferAttribute([], 3));
  for (const prepare of [true, false]) {
    for (const g of [flat, empty]) {
      const geometries = new Map(scene.geometries).set(id, g);
      assert.throws(() => makeCollider({ ...scene, geometries, prepare }), /leg_0\/rod\/rod\): mesh has no facet with area/);
    }
  }
});
