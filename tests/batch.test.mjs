// Draw-call batching (hwc/web/shared/batch.js, hw-console) on a synthetic model organized like the
// twin (hwc/web/shared/parts.js): a styled part draws its batch's parts until restored,
// and picking still names the part. The rigid sets (web/shared/kin/placement.js) against
// the placements they stand for need the built rig.json.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import * as THREE from 'three';
import { organize } from 'hwc/shared/parts.js';
import { BATCHED, batchModel } from 'hwc/shared/batch.js';
import { CATEGORIES } from 'hwc/shared/materials.js';
import { jointState, rigidSets } from '../web/shared/kin/placement.js';

const FINISHES = { matte: { roughness: 0.7, metalness: 0 }, metal: { roughness: 0.35, metalness: 0.85 },
  clear: { roughness: 0.1, metalness: 0, opacity: 0.3 } };
// frame: a row of boxes along x (two finishes, two colors), one see-through; plate: two boxes up high
const PARTS = [
  ['f0', 'frame/base/a', '#ff0000', 'matte', [0, 0, 0]], ['f1', 'frame/base/b', '#00ff00', 'matte', [20, 0, 0]],
  ['f2', 'frame/post/c', '#0000ff', 'metal', [40, 0, 0]], ['f3', 'frame/post/d', '#0000ff', 'metal', [60, 0, 0]],
  ['f4', 'frame/cover', '#ffffff', 'clear', [80, 0, 0]],
  ['p0', 'platform/plate', '#888888', 'matte', [0, 0, 50]], ['p1', 'platform/pin', '#444444', 'matte', [20, 0, 50]]];
const SETS = [{ key: 'frame', ids: ['f0', 'f1', 'f2', 'f3', 'f4'] }, { key: 'platform', ids: ['p0', 'p1'] }];

function model() {
  const scene = new THREE.Scene(), meshes = new Map();
  for (const [id, , , , at] of PARTS) {
    const g = new THREE.BoxGeometry(10, 10, 10).translate(...at); // CAD coordinates in the geometry
    const m = new THREE.Mesh(g);
    m.name = id;
    meshes.set(id, m);
  }
  const catalog = { finishes: FINISHES, parts: PARTS.map(([id, name, color, finish]) => ({ id, name, color, finish })) };
  const viewer = { THREE, scene, render: () => {}, moved: () => {} };
  const parts = organize(viewer, meshes, catalog);
  for (const m of parts.byId.values()) m.matrixAutoUpdate = false; // as rig.js
  const b = batchModel(THREE, parts.byId, SETS);
  b.sync();
  return { scene, parts, b };
}

// what a camera draws: shown (with every parent) and on its layer
const camera = new THREE.Layers();
function drawn(scene) {
  const out = [];
  scene.traverseVisible((o) => { if (o.isMesh && o.layers.test(camera)) out.push(o.userData.batch ? `batch:${o.userData.ids}` : o.userData.id); });
  return out.sort();
}
const ALL_BATCHED = ['batch:f0,f1', 'batch:f2,f3', 'batch:p0,p1', 'f4'];

test('alike parts of a rigid set draw as one mesh; a see-through part draws alone', () => {
  const { scene, b } = model();
  assert.deepEqual(drawn(scene), ALL_BATCHED);
  assert.deepEqual(b.stats(), { batches: 3, drawn: 3, parts: 6 });
  // vertex colors carry the parts' (linear) colors; the batch material is white
  const [red] = b.batches;
  const col = red.mesh.geometry.attributes.color, n = col.count / 2;
  assert.equal(col.count, 48); // two boxes of 24 vertices
  assert.deepEqual([col.getX(0), col.getY(0), col.getZ(0)], [1, 0, 0]);
  assert.deepEqual([col.getX(n), col.getY(n), col.getZ(n)], [0, 1, 0]);
  assert.equal(red.mesh.material.color.getHex(), 0xffffff);
  assert.equal(red.mesh.material.roughness, CATEGORIES.printed.roughness); // matte parts are 3D-printed plastic (materials.js)
});

test('styling a part unbatches its batch only; restoring batches it again', () => {
  const { scene, parts, b } = model();
  const expectStyled = ['batch:f2,f3', 'batch:p0,p1', 'f0', 'f1', 'f4'];
  for (const s of [{ color: '#123456' }, { opacity: 0.12 }, { finish: 'metal' }, { visible: false }]) {
    parts.style('frame/base/a', s);
    b.sync();
    const want = s.visible === false ? expectStyled.filter((x) => x !== 'f0') : expectStyled;
    assert.deepEqual(drawn(scene), want, JSON.stringify(s));
    parts.reset();
    b.sync();
    assert.deepEqual(drawn(scene), ALL_BATCHED, `restored after ${JSON.stringify(s)}`);
  }
  parts.colorize('frame/**');
  b.sync();
  assert.deepEqual(drawn(scene), ['f0', 'f1', 'f2', 'f3', 'f4']); // the rest hidden
  parts.reset();
  b.sync();
  assert.deepEqual(drawn(scene), ALL_BATCHED);
});

test('a glow, a hidden group or a part placed apart unbatches too', () => {
  const { scene, parts, b } = model();
  const pin = parts.byId.get('p1');
  pin.material.emissive.set('#cc8800'); // pick.js glow, set on the material directly
  pin.material.emissiveIntensity = 0.35;
  b.sync();
  assert.deepEqual(drawn(scene), ['batch:f0,f1', 'batch:f2,f3', 'f4', 'p0', 'p1']);
  pin.material.emissive.set(0);
  pin.material.emissiveIntensity = 1;
  b.sync();
  assert.deepEqual(drawn(scene), ALL_BATCHED);

  scene.getObjectByName('post').visible = false; // a group hidden: its parts are not drawn
  b.sync();
  assert.deepEqual(drawn(scene), ['batch:f0,f1', 'batch:p0,p1', 'f4']);
  scene.getObjectByName('post').visible = true;

  // the platform moved as one: the batch follows; one part off its body: its own draws
  const T = new THREE.Matrix4().makeRotationZ(0.3).setPosition(1, 2, 3);
  for (const id of ['p0', 'p1']) parts.byId.get(id).matrix.copy(T);
  b.sync();
  assert.deepEqual(drawn(scene), ALL_BATCHED);
  assert.ok(b.batches[2].mesh.matrix.equals(T));
  pin.matrix.makeTranslation(0, 0, 1);
  b.sync();
  assert.deepEqual(drawn(scene), ['batch:f0,f1', 'batch:f2,f3', 'f4', 'p0', 'p1']);
});

test('picking hits the part, not its batch', () => {
  const { scene, parts } = model();
  scene.updateMatrixWorld(true);
  const ray = new THREE.Raycaster(new THREE.Vector3(21, 2, 100), new THREE.Vector3(0, 0, -1));
  ray.layers.enable(BATCHED); // as web/control/pick.js
  const hits = ray.intersectObject(parts.root, true);
  assert.equal(hits[0].object.userData.id, 'p1'); // the platform pin above the frame part
  assert.equal(hits[1].object.userData.id, 'f1');
  assert.equal(hits.length, 2);
  assert.ok(hits.every((h) => !h.object.userData.batch));
});

test('rigid sets: every set is placed with one transform (built rig)', () => {
  const rigPath = new URL('../web/assets/rig.json', import.meta.url);
  assert.ok(existsSync(rigPath), 'web/assets/rig.json missing: run `npm run assets` first');
  const rig = JSON.parse(readFileSync(rigPath));
  const sets = rigidSets(rig);
  const ids = sets.flatMap((s) => s.ids);
  assert.equal(new Set(ids).size, ids.length, 'a part in two sets');
  const joints = (s) => rig.legs.map((g, i) => g.joints.map((j, k) => 0.1 * Math.sin(s + 6 * i + k))); // any: the host's
  for (const [pose, q] of [[[0, 0, 0, 0, 0, 0], joints(0)], [[5, -4, 6, 3, -2, 4], joints(1)]]) {
    const { place } = jointState(rig, pose, q);
    assert.equal(place.size, ids.length);
    for (const { key, ids: s } of sets) for (const id of s) assert.equal(place.get(id), place.get(s[0]), `${key}: ${id}`);
  }
});
