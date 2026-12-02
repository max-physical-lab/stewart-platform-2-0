// web/shared/kin: the plate's turn spelled once as numbers (hwc's hwc/web/shared/kin/math.js rotationOf, which poseT and the catch
// tracker use) and once as three.js objects (plate.js, which the ball and the Disturb scene use):
// both are Rz(yaw)·Ry(pitch)·Rx(roll), and the same pose puts a plate-frame point in the same place.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from 'three';
import { DEG, apply, mul3, mv3, poseT, rotationOf } from 'hwc/shared/kin/math.js';
import { plateEuler, plateToWorld } from '../web/shared/kin/plate.js';

const close = (a, b, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} vs ${b}`);
const rx = (a) => [1, 0, 0, 0, Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a)];
const ry = (a) => [Math.cos(a), 0, Math.sin(a), 0, 1, 0, -Math.sin(a), 0, Math.cos(a)];
const rz = (a) => [Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a), 0, 0, 0, 1];
const POSES = [[0, 0, 0, 0, 0, 0], [3, -4, 6, 8, -6, 15], [0, 0, 0, 7, -11, 23], [-20, 5, 30, -15, 12, -20]];
const C = [0, 0, 148.568];

test('rotationOf is Rz(yaw)·Ry(pitch)·Rx(roll), row-major', () => {
  for (const [, , , r, p, y] of POSES) {
    const want = mul3(rz(y * DEG), mul3(ry(p * DEG), rx(r * DEG)));
    rotationOf([0, 0, 0, r, p, y]).forEach((v, k) => close(v, want[k], 1e-12));
  }
});

test('plateEuler turns a vector as rotationOf does', () => {
  const v = [31, -17, 42];
  for (const pose of POSES) {
    const got = new THREE.Vector3(...v).applyEuler(plateEuler(THREE, pose)).toArray();
    mv3(rotationOf(pose), v).forEach((x, k) => close(got[k], x, 1e-9));
  }
});

test('plateToWorld is poseT about the platform center, on a plate-frame point', () => {
  const p = [-35, 12, 64];
  for (const pose of POSES) {
    const got = plateToWorld(THREE, C, pose, p).toArray();
    apply(poseT(pose, C), [C[0] + p[0], C[1] + p[1], C[2] + p[2]]).forEach((x, k) => close(got[k], x, 1e-9));
  }
});
