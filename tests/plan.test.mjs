// Host motion planning (web/sim/plan.js, setpoint.js) checked against the
// dynamics and the full simulator (run `npm run assets` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DEG } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';
import { makeDynamics } from '../web/sim/dynamics.js';
import { matVec } from '../web/sim/linalg.js';
import { mechModel } from '../web/sim/params.js';
import { budget, ceilingShare, minJerk, planMove, RPM_MAX, streamBudget, TORQUE_SHARE } from '../web/sim/plan.js';
import { makeStreamFilter } from '../web/sim/setpoint.js';
import { makeSim, simulate } from '../web/sim/sim.js';
import { loadScene } from '../design/scene.mjs';

const servo = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url))).params;
const scene = await loadScene();
const mech = mechModel(scene, scene.rig);
const ctx = () => { const P = makePlatform(scene.rig); return { P, dyn: makeDynamics(P, mech), mech, servo, rate: 800 }; };
const FROM = [0, 0, 0, 0, 0, 0], TO = [15, -10, 12, 8, -5, 10];

test('minimum-jerk profile: rest to rest, peak rate 1.875 at mid-move', () => {
  const near = (a, b) => a.forEach((x, k) => assert.ok(Math.abs(x - b[k]) < 1e-12, `${a} vs ${b}`));
  near(minJerk(0), [0, 0, 0]);
  near(minJerk(1), [1, 0, 0]);
  near(minJerk(0.5), [0.5, 1.875, 0]);
});

// Independent check on a 10× finer time grid: q(t) by IK, rates by finite
// differences in time, torque M q̈ + h + g from the dynamics, as shares of
// the planner's budget (speed ceiling; acceleration incl. F5 chatter).
function usage(plan) {
  const { P, dyn } = ctx(), K = 600, dt = plan.T / K, q = [];
  P.solve(FROM);
  for (let j = 0; j <= K; j++) q.push(P.solve(plan.trajectory(j * dt)).crankDeg.map((d) => d * DEG));
  const B = budget(mech, servo, 800);
  let speed = 0, torque = 0;
  P.reset(); P.solve(FROM);
  for (let j = 1; j < K; j++) {
    const qd = q[j].map((x, i) => (q[j + 1][i] - q[j - 1][i]) / (2 * dt));
    const qdd = q[j].map((x, i) => (q[j + 1][i] - 2 * x + q[j - 1][i]) / dt ** 2);
    const pose = plan.trajectory(j * dt);
    P.solve(pose);
    const { M, g, h } = dyn.model(pose, qd), Mq = matVec(M, qdd);
    speed = Math.max(speed, ...qd.map((x) => Math.abs(x) / B.wMax));
    torque = Math.max(torque, ...Mq.map((x, i) => ceilingShare(B, B.perTorque * Math.abs(x + h[i] + g[i])
      + B.chatter * Math.abs(qd[i]), Math.abs(qd[i]))));
  }
  return { speed, torque };
}

test('planned move: the shortest duration makes a drive limit just bind; speed scales it', () => {
  const p = planMove(ctx(), FROM, TO, 1);
  const u = usage(p), worst = Math.max(u.speed, u.torque);
  assert.ok(worst > 0.95 && worst < 1.01, `at T_min the binding limit is used ${worst} (speed ${u.speed}, torque ${u.torque})`);
  assert.equal(p.binding.kind, u.speed >= u.torque ? 'speed' : 'torque');
  const half = planMove(ctx(), FROM, TO, 0.5);
  assert.ok(Math.abs(half.T - 2 * p.T) < 1e-12);
  const end = p.trajectory(p.T);
  end.forEach((x, k) => assert.ok(Math.abs(x - TO[k]) < 1e-12));
  assert.equal(planMove(ctx(), TO, TO, 1).T, 0);
});

test('a full-speed planned move runs on the simulator without saturating the servos', () => {
  const p = planMove(ctx(), FROM, TO, 1);
  const res = simulate({ P: makePlatform(scene.rig), mech, servo, rate: 800,
    trajectory: p.trajectory, duration: p.T + 0.25 });
  assert.ok(res.stats.peakLoad < 1, `peak ${res.stats.peakLoad} of the drive ceiling`);
  // the per-leg load the panels show spans the same steps: its peak is the run's
  const shown = Math.max(...res.log.filter((r) => r.t > 0).flatMap((r) => r.load));
  assert.equal(shown, res.stats.peakLoad);
  const last = res.log.at(-1), err = Math.hypot(...last.pose.slice(0, 3).map((x, k) => x - TO[k]));
  assert.ok(err < 0.05, `settled translation error ${err} mm`);
});

// The filter's own motion, read through the joint-space budget it enforces:
// every crank rate within W and every motor acceleration within its room —
// exactly for the budget it last evaluated (worstW, worstA), and within the
// refresh lag for the budget at the pose itself (trueW, trueA; every 4th
// tick). start: {pose, vel} handed over (default: at rest at home); wFrom:
// from which time (s) the crank-rate ceiling is checked.
function streamRun(target, seconds = 2, start = null, wFrom = 0) {
  const b = streamBudget(ctx()), truth = streamBudget(ctx()), dt = 1 / 800;
  let used = null;
  const f = makeStreamFilter({ ...b, at: (pose) => (used = b.at(pose)) });
  if (start) f.reset(start.pose, start.vel);
  f.set(target);
  let x = f.at(0), v = start ? [...start.vel] : new Array(6).fill(0);
  let worstW = 0, worstA = 0, trueW = 0, trueA = 0, overshoot = 0;
  const share = (M, u, cap) => Math.max(...M.map((r, i) => Math.abs(r.reduce((s, m, k) => s + m * u[k], 0)) / cap[i]));
  const wCap = new Array(6).fill(b.W);
  for (let j = 1; j <= seconds * 800; j++) {
    const y = f.at(j * dt), w = y.map((yk, k) => (yk - x[k]) / dt);
    const acc = w.map((wk, k) => (wk - v[k]) / dt), here = j % 4 ? null : truth.at(y);
    if (j * dt >= wFrom) {
      worstW = Math.max(worstW, share(used.J, w, wCap));
      if (here) trueW = Math.max(trueW, share(here.J, w, wCap));
    }
    worstA = Math.max(worstA, share(used.A, acc, used.room));
    if (here) trueA = Math.max(trueA, share(here.A, acc, here.room));
    y.forEach((yk, k) => { overshoot = Math.max(overshoot, Math.sign(target[k]) * (yk - target[k])); });
    x = y; v = w;
  }
  return { x, worstW, worstA, trueW, trueA, overshoot };
}

test('stream filter: single and combined targets reached inside the joint-space budget', () => {
  for (const target of [[30, 0, 0, 0, 0, 0], [0, 0, 0, 15, 0, 0], [20, -15, 10, 6, -4, 12]]) {
    const r = streamRun(target);
    assert.ok(r.worstW <= 1 + 1e-9, `${target}: crank rate at ${r.worstW} of the ceiling`);
    assert.ok(r.worstA <= 1 + 1e-6, `${target}: motor acceleration at ${r.worstA} of the room`);
    assert.ok(r.trueW < 1.03 && r.trueA < 1.03, `${target}: at the pose itself, crank rate ${r.trueW}, acceleration ${r.trueA}`);
    assert.ok(r.overshoot < 0.01, `${target}: overshoot ${r.overshoot}`);
    r.x.forEach((x, k) => assert.ok(Math.abs(x - target[k]) < 1e-3, `${target}: axis ${k} at ${x}`));
  }
  // one axis alone gets the whole budget (the crank speed ceiling binds on a long heave)
  assert.ok(streamRun([0, 0, 30, 0, 0, 0]).worstW > 0.99);
});

test('stream filter: taken over at twice the crank-rate ceiling, it brakes inside the acceleration room', () => {
  const b = streamBudget(ctx()), vz = (2 * b.W) / Math.max(...b.at([0, 0, 5, 0, 0, 0]).J.map((r) => Math.abs(r[2])));
  const r = streamRun([0, 0, 40, 0, 0, 0], 3, { pose: [0, 0, 5, 0, 0, 0], vel: [0, 0, vz, 0, 0, 0] }, 0.3);
  assert.ok(r.worstA <= 1 + 1e-6, `motor acceleration at ${r.worstA} of the room`);
  assert.ok(r.worstW <= 1 + 1e-9, `crank rate at ${r.worstW} of the ceiling after 0.3 s`);
  assert.ok(Math.abs(r.x[2] - 40) < 1e-3, `z at ${r.x[2]}`);
});

// A fast slider stream far from home (x = ±25 mm, y and yaw reversing): with
// the budget at home the crank rates there ran 1.28 W and the drives
// saturated (peak load 1.0); with it at the setpoint's pose they stay inside
// the planner's share. As on the control page: a planned move to the start,
// then the filter takes over and one slider jumps every 250 ms.
test('stream filter: a fast slider stream far from home stays inside the drive ceiling', () => {
  const START = [15, -10, 12, 8, -5, 10], HOME = [0, 0, 0, 0, 0, 0];
  const jumps = [[0, 25], [1, -15], [5, 20], [0, -25], [1, 15], [5, -20], [0, 25], [3, 12]];
  const { P, dyn } = ctx(), plan = planMove(ctx(), HOME, START, 1), t1 = plan.T + 0.3;
  const filter = makeStreamFilter(streamBudget({ P, dyn, mech, servo, rate: 800 }), START), cmd = [...START];
  let k = 0;
  const setpoint = (t) => {
    if (t < plan.T) return plan.trajectory(t);
    for (; k < jumps.length && t >= t1 + 0.25 * k; k++) { cmd[jumps[k][0]] = jumps[k][1]; filter.set(cmd); }
    return filter.at(t);
  };
  const sim = makeSim({ P: makePlatform(scene.rig), mech, servo, rate: 800, modelPeriod: 4e-3,
    speed: RPM_MAX, setpoint, statsFrom: t1 });
  sim.advance(t1 + 0.25 * jumps.length + 0.25);
  const { peakLoad } = sim.stats();
  assert.ok(peakLoad < TORQUE_SHARE, `peak drive load ${peakLoad} (share ${TORQUE_SHARE})`);
});
