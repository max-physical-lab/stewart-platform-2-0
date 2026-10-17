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
import { axisLimits, budget, minJerk, planMove } from '../web/sim/plan.js';
import { makeStreamFilter } from '../web/sim/setpoint.js';
import { simulate } from '../web/sim/sim.js';
import { loadScene } from '../design/scene.mjs';

const servo = JSON.parse(readFileSync(new URL('../web/assets/servo.json', import.meta.url))).params;
const scene = await loadScene();
const mech = mechModel(scene, scene.rig);
const ctx = () => { const P = makePlatform(scene.rig); return { P, dyn: makeDynamics(P, mech), mech, servo }; };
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
    torque = Math.max(torque, ...Mq.map((x, i) => (B.perTorque * Math.abs(x + h[i] + g[i])
      + B.chatter * Math.abs(qd[i])) / B.aMax));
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
  assert.ok(res.stats.peakTorque < res.saturation, `peak ${res.stats.peakTorque} of ${res.saturation}`);
  const last = res.log.at(-1), err = Math.hypot(...last.pose.slice(0, 3).map((x, k) => x - TO[k]));
  assert.ok(err < 0.05, `settled translation error ${err} mm`);
});

test('stream filter: reaches a held target without overshoot, inside the axis limits', () => {
  const lim = axisLimits(ctx()), f = makeStreamFilter(lim), target = [20, -15, 10, 6, -4, 12];
  lim.forEach(([v, a]) => assert.ok(v > 0 && a > 0 && Number.isFinite(v) && Number.isFinite(a)));
  f.set(target);
  const dt = 1 / 800;
  let prev = f.at(0), vPrev = new Array(6).fill(0);
  for (let j = 1; j <= 1600; j++) {
    const x = f.at(j * dt), v = x.map((xi, k) => (xi - prev[k]) / dt);
    v.forEach((vk, k) => {
      assert.ok(Math.abs(vk) <= lim[k][0] * (1 + 1e-9), `axis ${k} speed ${vk} > ${lim[k][0]}`);
      assert.ok(Math.abs(vk - vPrev[k]) / dt <= lim[k][1] * (1 + 1e-6), `axis ${k} acceleration`);
      assert.ok(Math.sign(target[k]) * (x[k] - target[k]) <= 1e-9, `axis ${k} overshoots`);
    });
    prev = x; vPrev = v;
  }
  prev.forEach((x, k) => assert.ok(Math.abs(x - target[k]) < 1e-3, `axis ${k} at ${x}, target ${target[k]}`));
});
