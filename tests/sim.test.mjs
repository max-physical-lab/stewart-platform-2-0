// Simulator pieces: servo parity with the Python fit, mass properties,
// dynamics consistency (run `npm run assets` first: build, space (limits, extents, MJCF ranges), servo fit).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { BoxGeometry } from 'three';
import { makePlatform } from '../web/kin/platform.js';
import { makeDynamics } from '../web/sim/dynamics.js';
import { matVec, solve } from '../web/sim/linalg.js';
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
    for (let j = 0; j < 6; j++) assert.ok(Math.abs(M[i][j] - M[j][i]) < 1e-9 * M[i][i]);
  }
  const L = M.map(() => new Array(6).fill(0)); // Cholesky succeeds <=> positive definite
  for (let i = 0; i < 6; i++) {
    for (let j = 0; j <= i; j++) {
      const s = M[i][j] - L[i].slice(0, j).reduce((a, x, k) => a + x * L[j][k], 0);
      if (i === j) { assert.ok(s > 0, `pivot ${i}: ${s}`); L[i][i] = Math.sqrt(s); } else L[i][j] = s / L[j][j];
    }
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

// Free inertial motion (actuators cancel gravity exactly, τ = g) conserves
// kinetic energy ½ q̇ᵀMq̇ only if the velocity-product torques h are right.
test('Coriolis/centrifugal terms: kinetic energy conserved in free motion', () => {
  const run = (withH) => {
    const P = makePlatform(scene.rig), dyn = makeDynamics(P, mech);
    P.solve([0, 0, 0, 0, 0, 0]);
    let pose = [0, 0, 0, 0, 0, 0], q = P.lastQ().map((l) => l[0]);
    const SI = [1e-3, 1e-3, 1e-3, Math.PI / 180, Math.PI / 180, Math.PI / 180];
    let qd = matVec(dyn.model(pose).Jq, [60, 0, 80, 30, -20, 40].map((v, k) => v * SI[k]));
    const acc = (qq, vv) => {
      pose = dyn.fk(qq, pose);
      const { M, h } = dyn.model(pose, vv);
      return { qdd: solve(M, (withH ? h : h.map(() => 0)).map((x) => -x)), M };
    };
    const energy = (qq, vv) => { const { M } = acc(qq, vv); return 0.5 * vv.reduce((s, v, i) => s + v * matVec(M, vv)[i], 0); };
    const T0 = energy(q, qd), dt = 2e-3;
    for (let k = 0; k < 40; k++) { // RK4
      const f = (qq, vv) => [vv, acc(qq, vv).qdd];
      const ax = (a, b, c) => a.map((x, i) => x + c * b[i]);
      const [k1q, k1v] = f(q, qd), [k2q, k2v] = f(ax(q, k1q, dt / 2), ax(qd, k1v, dt / 2));
      const [k3q, k3v] = f(ax(q, k2q, dt / 2), ax(qd, k2v, dt / 2)), [k4q, k4v] = f(ax(q, k3q, dt), ax(qd, k3v, dt));
      q = q.map((x, i) => x + (dt / 6) * (k1q[i] + 2 * k2q[i] + 2 * k3q[i] + k4q[i]));
      qd = qd.map((x, i) => x + (dt / 6) * (k1v[i] + 2 * k2v[i] + 2 * k3v[i] + k4v[i]));
    }
    return Math.abs(energy(q, qd) / T0 - 1);
  };
  const drift = run(true), without = run(false);
  assert.ok(drift < 1e-3, `energy drift ${drift}`);
  assert.ok(without > 10 * drift, `test not sensitive: without h ${without}, with ${drift}`);
});

// The energy test only sees q̇ᵀh; the whole vector must equal the Lagrangian
// form h = Ṁq̇ − ½·∂(q̇ᵀMq̇)/∂q (M differenced through FK). A sign error in the
// gyroscopic ω × Iω term (zero power) shows up here as ~10 % (checked).
test('Coriolis/centrifugal vector matches the Lagrangian form', () => {
  const P = makePlatform(scene.rig), dyn = makeDynamics(P, mech), d = 3e-4;
  const SI = [1e-3, 1e-3, 1e-3, Math.PI / 180, Math.PI / 180, Math.PI / 180];
  for (const pose of [[0, 0, 0, 0, 0, 0], [5, -8, 6, 7, -5, 10]]) {
    P.reset(); P.solve(pose);
    const q = P.lastQ().map((l) => l[0]);
    const qd = matVec(dyn.model(pose).Jq, [60, 0, 80, 30, -20, 40].map((v, k) => v * SI[k]));
    const { h } = dyn.model(pose, qd);
    const M = (dq) => dyn.model(dyn.fk(q.map((x, i) => x + dq[i]), pose)).M;
    const quad = (A) => qd.reduce((s, v, i) => s + v * matVec(A, qd)[i], 0);
    const Mp = M(qd.map((v) => v * d)), Mm = M(qd.map((v) => -v * d));
    const Mdq = matVec(Mp.map((r, i) => r.map((x, j) => (x - Mm[i][j]) / (2 * d))), qd);
    const ref = qd.map((_, i) => {
      const e = qd.map((__, k) => (k === i ? d : 0));
      return Mdq[i] - (quad(M(e)) - quad(M(e.map((x) => -x)))) / (4 * d);
    });
    const err = Math.hypot(...ref.map((x, i) => x - h[i])) / Math.hypot(...ref);
    assert.ok(err < 1e-4, `pose ${pose}: |h − h_Lagrange|/|h| = ${err}`);
  }
});

// The live engine runs the mechanism model every 4 ms (servo still every
// DT, host at 800 Hz): it must follow the 1 ms reference closely.
test('a 4 ms model period follows the 1 ms reference', async () => {
  const { simulate } = await import('../web/sim/sim.js');
  const { SCENARIOS } = await import('../web/sim/scenarios.js');
  for (const name of ['heave', 'push']) { // push: the wrench is sampled at model updates (≤ 4 ms late)
    const run = (modelPeriod) => simulate({ P: makePlatform(scene.rig), mech, servo: servoJson.params,
      ...SCENARIOS[name], home: [0, 0, 0, 0, 0, 0], rate: 800, modelPeriod });
    const a = run(1e-3), b = run(4e-3);
    let dx = 0, dtau = 0;
    a.log.forEach((r, i) => {
      dx = Math.max(dx, Math.hypot(...r.pose.slice(0, 3).map((x, k) => x - b.log[i].pose[k])));
      dtau = Math.max(dtau, ...r.motorTorque.map((x, k) => Math.abs(x - b.log[i].motorTorque[k])));
    });
    assert.ok(dx < 2e-3, `${name}: pose differs by ${dx} mm`);
    assert.ok(dtau < 0.01 * a.saturation, `${name}: motor torque differs by ${dtau} N·m`);
  }
});

test('FK with a stale chord Jacobian agrees with full Newton (and falls back)', () => {
  const P = makePlatform(scene.rig), dyn = makeDynamics(P, mech), pose = [12, -9, 18, 9, -7, 14];
  P.solve([0, 0, 0, 0, 0, 0]);
  const Jhome = dyn.model([0, 0, 0, 0, 0, 0]).Jq;
  const q = P.solve(pose).legs.map((l) => l.q[0]);
  const a = dyn.fk(q, [0, 0, 0, 0, 0, 0]), b = dyn.fk(q, [0, 0, 0, 0, 0, 0], Jhome);
  a.forEach((x, k) => assert.ok(Math.abs(x - pose[k]) < 1e-6 && Math.abs(b[k] - pose[k]) < 1e-6, `${a} / ${b} vs ${pose}`));
});

test('a run starts at rest at home and plays the scenario as offsets from it', async () => {
  const { simulate } = await import('../web/sim/sim.js');
  const { SCENARIOS } = await import('../web/sim/scenarios.js');
  const home = [0, 0, 30, 0, 0, 0], at = (p) => p.map((x, k) => home[k] + x);
  const opts = { P: makePlatform(scene.rig), mech, servo: servoJson.params, ...SCENARIOS.heave, rate: 800 };
  const res = simulate({ ...opts, home });
  const first = res.log[0], last = res.log.at(-1);
  assert.deepEqual(first.target, home);
  assert.ok(Math.hypot(...first.pose.map((x, k) => x - home[k])) < 0.05, `${first.pose}`); // gravity sag only
  assert.ok(Math.max(...first.qd.map(Math.abs)) < 1e-2, `${first.qd}`); // at rest (one servo step in)
  assert.deepEqual(last.target.map((x) => +x.toFixed(9)), at(SCENARIOS.heave.trajectory(SCENARIOS.heave.duration)));
  assert.throws(() => simulate(opts), /home/); // no default pose
});
