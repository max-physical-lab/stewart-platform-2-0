// The page's scene, matrix by matrix (tests/test_web_scene.py):
//   node tests/scene_hash.mjs <assets dir> tests/fixtures/scene_cases.json  ->  ["<sha256>", …]
// The model as loaded, then after each of the cases (a pose and the joints the host solved for it), is placed by this
// machine's page code (hwc's organize and drawing, rig.js) without a GPU, and every node of the scene is hashed:
// its name (a batch: its parts), visibility and the 16 elements of its matrix, each to 1e-9 (mm, or a cosine). V8's sines are not the same bits
// on ARM and x86: 10 of these 73 440 elements differ, by 7e-15 at most.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { organize } from 'hwc/shared/parts.js';
import { attachRobot } from 'hwc/shared/robot.js';
import { asRobot } from 'hwc/shared/kin/rigv1.js';
import { attachRig } from '../web/shared/rig.js';

const [dir, casesPath] = process.argv.slice(2);
const read = (n) => readFileSync(`${dir}/${n}`);
const catalog = JSON.parse(read('catalog.json')), rig = JSON.parse(read('rig.json'));
const glb = read('model.glb');
const gltf = await new GLTFLoader().parseAsync(glb.buffer.slice(glb.byteOffset, glb.byteOffset + glb.byteLength), '');
const meshes = new Map();
gltf.scene.traverse((o) => { if (o.isMesh) meshes.set(o.name, o); });
const scene = new THREE.Scene();
const passes = [];
const v = { THREE, scene, render() {}, moved() {}, flush() {}, warm() {}, track() {}, stage: { centre: () => ({ toArray: () => [0, 0, 0] }) },
  addPass: (fn, first) => (first ? passes.unshift(fn) : passes.push(fn)) };
const parts = organize(v, meshes, catalog);
const kin = attachRig(attachRobot(v, parts.byId, asRobot(rig)));

function digest() {
  for (const p of passes) p();
  const h = createHash('sha256');
  const walk = (o, path) => {
    const label = o.userData?.batch ? `batch:${o.userData.ids.join(',')}` : `${path}/${o.name}`;
    h.update(`${label}|${o.visible}|`);
    h.update(o.matrix.elements.map((x) => Math.round(x * 1e9)).join());
    for (const c of o.children) walk(c, label);
  };
  walk(scene, '');
  return h.digest('hex');
}

const cases = JSON.parse(readFileSync(casesPath, 'utf8'));
const out = [digest()]; // the model as loaded, before any pose
for (const { pose, joints } of cases) { kin.place(pose, joints); out.push(digest()); }
console.log(JSON.stringify(out));
