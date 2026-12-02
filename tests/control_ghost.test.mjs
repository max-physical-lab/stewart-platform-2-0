// The ghost (web/control/ghost.js), a pure renderer, on a synthetic rig: the
// plate and its bolted mounts from the pose, the legs from the joints given
// (what to show is web/control/target.js's: tests/control_target.test.mjs).
import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three';
import { makeGhost } from '../web/control/ghost.js';
import { chain } from '../web/shared/kin/placement.js';

globalThis.document = { documentElement: {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
globalThis.MutationObserver = class { observe() {} }; // hwc's token() watches the theme
globalThis.window = { matchMedia: () => ({ addEventListener() {} }) };

const I = { R: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], t: [0, 0, 0] };
const BODIES = ['crank', 'crank_yoke', 'rod', 'rod_yoke', 'fork', 'mount'];
const rig = {
  frame: ['f'], bodies: BODIES, platform: { ids: ['p'], center: [0, 0, 100], home: I },
  legs: [0, 1, 2, 3, 4, 5].map((i) => ({
    joints: BODIES.map((b, k) => ({ point: [10 * i, k, 0], dir: [k % 2, 1 - (k % 2), 0] })),
    bodies: Object.fromEntries(BODIES.map((b) => [b, [`l${i}${b}`]])), mount: I })),
};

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

const P = (x) => [x, 0, 0, 0, 0, 0];
const J = (a) => rig.legs.map(() => [a, 0, 0, 0, 0, 0]);
const round = (xs) => xs.map((x) => +x.toFixed(9));
const crankAt = (a) => { const { R, t } = chain(rig.legs[0], J(a)[0])[0]; return [R[0], R[3], R[6], 0, R[1], R[4], R[7], 0, R[2], R[5], R[8], 0, t[0], t[1], t[2], 1]; };

test('show: the plate at its pose, the legs on the joints given, or none', () => {
  const { g, legs, at, crank0 } = ghost();
  g.show({ plate: P(5), legs: J(0.2) });
  assert.deepEqual(at(), [5, 0, 0]);
  assert.ok(legs.visible);
  assert.deepEqual(round(crank0()), round(crankAt(0.2)));
  g.show({ plate: P(9), legs: null });
  assert.deepEqual(at(), [9, 0, 0]);
  assert.ok(!legs.visible);
});

test("place: the host's target, the same again draws nothing; after a slider show it draws again", () => {
  const { g, at, legs } = ghost();
  g.place(P(3), J(0.05));
  assert.deepEqual(at(), [3, 0, 0]);
  g.show({ plate: P(7), legs: null });
  g.place(P(3), J(0.05));
  assert.deepEqual(at(), [3, 0, 0]);
  assert.ok(legs.visible);
  g.place(P(4), null); // it does not close: the ghost stays
  assert.deepEqual(at(), [3, 0, 0]);
});

test('a second ghost has its own material, name and opacity; the defaults are unchanged', () => {
  const scene = new THREE.Scene(), byId = new Map();
  for (const id of [...rig.platform.ids, ...rig.legs.flatMap((g) => BODIES.map((b) => g.bodies[b][0]))]) {
    byId.set(id, { geometry: new THREE.BoxGeometry(1, 1, 1) });
  }
  const app = { v: { THREE, scene, render: () => {}, stage: { watchTheme: () => {} } }, rig, parts: { byId } };
  makeGhost(app);
  makeGhost(app, { token: '--stage-simghost', opacity: 0.22, name: 'simghost', order: 3 });
  const a = scene.getObjectByName('ghost'), b = scene.getObjectByName('simghost');
  assert.ok(a && b && scene.getObjectByName('simghost-legs') && scene.getObjectByName('ghost-legs'));
  const ma = a.children.find((c) => c.isMesh), mb = b.children.find((c) => c.isMesh);
  assert.notEqual(ma.material, mb.material);
  assert.equal(ma.material.opacity, 0.28);
  assert.equal(ma.renderOrder, 2);
  assert.equal(mb.material.opacity, 0.22);
  assert.equal(mb.renderOrder, 3);
});
