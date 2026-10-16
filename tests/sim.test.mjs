// Simulator pieces: servo parity with the Python fit, mass properties,
// dynamics consistency (run `npm run build` and `python -m mech.servo_fit` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { BoxGeometry } from 'three';
import { makePlatform } from '../web/kin/platform.js';
import { makeDynamics } from '../web/sim/dynamics.js';
import { meshProps } from '../web/sim/massprops.js';
import { mechModel } from '../web/sim/params.js';
import { makeServo } from '../web/sim/servo.js';
import { loadScene } from '../design/scene.mjs';

const servoJson = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url)));
const RPM = (2 * Math.PI) / 60;

test('servo.js reproduces the fitted Python model step for step', () => {
  const p = servoJson.params, { cmd, t_end: tEnd, theta, every } = servoJson.parity;
  const [, v, slew, target] = cmd;
  const acc = slew === null || !Number.isFinite(slew) ? 0 : Math.round(256 - 20000 / (slew / RPM));
  const s = makeServo(p, 0);
  s.command(0, target, v / RPM, acc);
  let th = 0, om = 0;
  for (let i = 0; i * p.dt <= tEnd + 1e-12; i++) {
    const a = s.step(i * p.dt, th, om);
    om += a * p.dt; th += om * p.dt;
    if (i % every === 0) assert.ok(Math.abs(th - theta[i / every]) < 1e-9, `step ${i}: ${th} vs ${theta[i / every]}`);
  }
});

test('mesh mass properties match a box analytically', () => {
  const g = new BoxGeometry(10, 20, 40).translate(1, 2, 3);
  const { V, c, I } = meshProps(g);
  assert.ok(Math.abs(V - 8000) < 1e-6);
  [1, 2, 3].forEach((x, k) => assert.ok(Math.abs(c[k] - x) < 1e-9));
  const ixx = (V / 12) * (20 ** 2 + 40 ** 2), izz = (V / 12) * (10 ** 2 + 20 ** 2);
  assert.ok(Math.abs(I[0] - ixx) / ixx < 1e-9 && Math.abs(I[8] - izz) / izz < 1e-9);
  assert.ok(Math.abs(I[1]) < 1e-6);
});

const scene = await loadScene();
const mech = mechModel(scene, scene.rig);

test('mass matrix is symmetric positive definite; gravity matches the potential', () => {
  const P = makePlatform(scene.rig), dyn = makeDynamics(P, mech), pose = [3, -2, 5, 4, -3, 6];
  P.solve(pose);
  const { M, g } = dyn.model(pose);
  for (let i = 0; i < 6; i++) {
    assert.ok(M[i][i] > 0);
    for (let j = 0; j < 6; j++) assert.ok(Math.abs(M[i][j] - M[j][i]) < 1e-9 * M[i][i]);
  }
  // g = ∂V/∂q: move crank i by δ (others fixed, FK), compare ΔV/δ
  const q = P.lastQ().map((l) => l[0]), d = 1e-5;
  for (let i = 0; i < 6; i++) {
    const at = (s) => dyn.potential(dyn.fk(q.map((x, k) => x + (k === i ? s : 0)), pose));
    const fd = (at(d) - at(-d)) / (2 * d);
    assert.ok(Math.abs(fd - g[i]) < 1e-3 * Math.max(...g.map(Math.abs)), `crank ${i}: ${fd} vs ${g[i]}`);
  }
});

test('FK inverts IK', () => {
  const P = makePlatform(scene.rig), dyn = makeDynamics(P, mech), pose = [4, 2, 8, 3, 5, -7];
  const r = P.solve(pose);
  const x = dyn.fk(r.legs.map((l) => l.q[0]), [0, 0, 0, 0, 0, 0]);
  x.forEach((v, k) => assert.ok(Math.abs(v - pose[k]) < 1e-6, `${x} vs ${pose}`));
});
