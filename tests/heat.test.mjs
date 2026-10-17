// Heat-map geometry (web/control/refine.js, field.js) on synthetic meshes:
// no build needed.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from 'three';
import { refine } from '../web/control/refine.js';
import { makeField } from '../web/control/field.js';

const V = (x, y, z = 0) => new THREE.Vector3(x, y, z);
const run = (gen) => { for (let r = gen.next(); ; r = gen.next()) if (r.done) return r.value; };
const area = ([a, b, c]) => new THREE.Triangle(a, b, c).getArea();
const longest = ([a, b, c]) => Math.max(a.distanceTo(b), b.distanceTo(c), c.distanceTo(a));

test('a 0.5 × 99 mm sliver is cut along its length only, its area kept', () => {
  const sliver = [V(0, 0), V(99, 0), V(99, 0.5)];
  const [out] = run(refine([{ facets: [sliver], keep: () => true }], { res: 1.25, budget: 1e6 }));
  assert.ok(out.every((f) => longest(f) <= 1.25 + 1e-9));
  assert.ok(Math.abs(out.reduce((s, f) => s + area(f), 0) - area(sliver)) < 1e-6);
  // bands halved until their diagonal fits: 128 bands of 0.77 mm, two facets each;
  // longest-edge bisection alone makes 2187 (3^7)
  assert.ok(out.length <= 260, `${out.length} facets`);
});

test('a flat cap is bisected into two slivers, not cut into four caps', () => {
  const cap = [V(0, 0), V(100, 0), V(50, 0.5)]; // cutting into four: 4^7 = 16384 facets
  const [out] = run(refine([{ facets: [cap], keep: () => true }], { res: 1.25, budget: 1e6 }));
  assert.ok(out.every((f) => longest(f) <= 1.25 + 1e-9));
  assert.ok(Math.abs(out.reduce((s, f) => s + area(f), 0) - area(cap)) < 1e-6);
  assert.ok(out.length <= 300, `${out.length} facets`);
});

test('a binding budget leaves every mesh at the same resolution', () => {
  const big = [V(0, 0), V(100, 0), V(0, 100)], small = [V(0, 0), V(10, 0), V(0, 10)];
  const out = run(refine([{ facets: [small], keep: () => true }, { facets: [big], keep: () => true }],
    { res: 0.1, budget: 2000 }));
  const total = out.reduce((n, f) => n + f.length, 0);
  assert.ok(total <= 2000, `${total} facets`);
  const [ls, lb] = out.map((f) => Math.max(...f.map(longest)));
  assert.ok(lb / ls < 2.01 && ls / lb < 2.01, `longest ${ls} vs ${lb}`);
});

test('keep() drops pieces before they are cut', () => {
  const sq = [V(0, 0), V(10, 0), V(0, 10)];
  const [out] = run(refine([{ facets: [sq], keep: (a, b, c) => Math.min(a.x, b.x, c.x) < 2 }], { res: 1, budget: 1e6 }));
  assert.ok(out.length > 0 && out.every((f) => Math.min(...f.map((p) => p.x)) < 2));
});

// A wedge (triangular prism, apex half-angle ~10°) whose ridge runs along z at
// the origin, pointing +x; outward winding.
function wedge() {
  const L = 20, w = 3.5, H = 10;
  const p = [[0, 0, -H], [-L, -w, -H], [-L, w, -H], [0, 0, H], [-L, -w, H], [-L, w, H]].flat();
  const quad = (a, b, c, d) => [a, b, c, a, c, d];
  const index = [0, 1, 2, 3, 5, 4, ...quad(0, 3, 4, 1), ...quad(1, 4, 5, 2), ...quad(2, 5, 3, 0)];
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3));
  g.setIndex(index);
  return g;
}
const I = new THREE.Matrix4();
const fieldOf = (g) => {
  const field = makeField(THREE, { byId: new Map([[1, { geometry: g }]]) });
  return { field, partners: [{ bvh: field.tree(1), rel: I, toWorld: I, zone: null }] };
};

test('the sign holds around a sharp ridge (pseudo-normal, not one face)', () => {
  const g = wedge();
  const pos = g.attributes.position, idx = g.index, n = new THREE.Vector3();
  for (let f = 0; f < idx.count; f += 3) { // the mesh is wound outward
    new THREE.Triangle().setFromAttributeAndIndices(pos, idx.getX(f), idx.getX(f + 1), idx.getX(f + 2)).getNormal(n);
    const c = [0, 1, 2].map((k) => V(pos.getX(idx.getX(f + k)), pos.getY(idx.getX(f + k)), pos.getZ(idx.getX(f + k))))
      .reduce((s, v) => s.add(v), V(0, 0)).divideScalar(3);
    assert.ok(n.dot(c.sub(V(-12, 0, 0))) > 0, 'outward winding');
  }
  const { field, partners } = fieldOf(g);
  // outside, in the ridge's normal cone (±80°): the closest point is on the ridge
  for (const deg of [-75, -60, -40, 0, 40, 60, 75]) {
    const t = (deg * Math.PI) / 180, p = V(0.5 * Math.cos(t), 0.5 * Math.sin(t), 1);
    const { d } = field.sample(p, partners, 5);
    assert.ok(Math.abs(d - 0.5) < 1e-4, `${deg}°: d ${d}`);
  }
  for (const p of [V(-1, 0.05, 1), V(-5, 0.5, -3), V(-15, -2, 0)]) assert.ok(field.sample(p, partners, 5).d < 0, `${p.toArray()}`);
});

test('a facet reaching out of a bearing zone is kept; one wholly inside is not', () => {
  const box = new THREE.BoxGeometry(2, 2, 2).translate(0, 0, -1.5); // top face at z = -0.5
  const { field, partners } = fieldOf(box);
  // a big facet whose centroid (x 26.7) is in the zone, its corner a 0.5 mm over the box is not
  partners[0].zone = (p) => p.x > 3;
  const [a, b, c] = [V(0, 0), V(40, -20), V(40, 20)];
  assert.ok(field.probe(partners, 4, 8).keep(a, b, c, a.distanceTo(b)));
  // a small facet 0.5 mm over the box: kept, unless the zone holds all of it
  const small = [V(0, 0), V(0.8, 0), V(0, 0.8)], edge = small[1].distanceTo(small[2]);
  partners[0].zone = null;
  assert.ok(field.probe(partners, 4, 8).keep(...small, edge));
  partners[0].zone = () => true;
  assert.ok(!field.probe(partners, 4, 8).keep(...small, edge));
});
