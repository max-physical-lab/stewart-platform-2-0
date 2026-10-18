// The JS side of space/bench.py: the same workloads on web/collide and
// web/motion, timed here (wall and process CPU, scene loading apart), one
// JSON request per stdin line, one answer per stdout line:
//   {op, ...args} -> {ms, cpuMs, out} | {error}
// First line: {ready, setupMs, setupCpuMs} (scene, colliders, spaces, warm-up).
//   node space/bench.mjs
import { readFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits, sweepLimits, sweepPartners } from '../web/collide/limits.js';
import { makePlatform } from '../web/kin/platform.js';
import { poseState } from '../web/kin/placement.js';
import { ERR } from '../web/motion/error.js';
import { run } from '../web/motion/extent.js';
import { tilt } from '../web/motion/home.js';
import { CLEAR, stopText } from '../web/motion/kinematic.js';
import { makeSpace } from '../web/motion/space.js';
import { loadScene } from '../design/scene.mjs';

const cpu = () => { const u = process.cpuUsage(); return (u.user + u.system) / 1e3; };
const t0 = performance.now(), c0 = cpu();
const scene = await loadScene();
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const limits = makeLimits(file, scene.rig, { catalog: scene.catalog });
const C = makeCollider(scene);
const spaces = { design: makeSpace({ rig: scene.rig, collider: C, limits, err: null }),
  machine: makeSpace({ rig: scene.rig, collider: C, limits, err: ERR }) };
const P = makePlatform(scene.rig);
// warm-up, the same as space/bench.py's (its numba kernels load from the cache there)
for (const sp of Object.values(spaces)) sp.segment(sp.platform(), [0, 0, 5, 0, 0, 0]);
P.solve([0, 0, 5, 0, 0, 0]);
C.check(poseState(scene.rig, P.solve([0, 0, 5, 0, 0, 0])));
P.reset();

const stop = (s) => s && { ...s, text: stopText(s) };
const report = (rep) => ({
  collisions: rep.collisions.map(({ a, b, kind }) => ({ a, b, kind })),
  near: rep.near.map(({ a, b, kind, d }) => ({ a, b, kind, d })) });

const ops = {
  ik({ poses }) { // each from zero
    return poses.map((p) => { P.reset(); const r = P.solve(p); return { ok: r.ok, q: r.ok ? r.legs.map((l) => l.q) : null }; });
  },
  report({ poses }) { // the full report: every pair's meshes, no tables
    return poses.map((p) => {
      P.reset();
      const r = P.solve(p);
      return r.ok ? report(C.check(poseState(scene.rig, r))) : null;
    });
  },
  check({ poses, space }) { // the motion space's verdict at each pose, from zero
    const sp = spaces[space], Q = sp.platform();
    return poses.map((p) => { Q.reset(); return stop(sp.check(Q, p).stop); });
  },
  limits() {
    const table = sweepLimits(C, scene.rig);
    return { table, partners: { margin: CLEAR, table: sweepPartners(C, scene.rig, CLEAR) } };
  },
  reach({ targets, space }) { // design/reach.mjs: a walk from zero, then each axis's slice
    const sp = spaces[space];
    return targets.map((to) => {
      const Q = sp.platform(), r = sp.segment(Q, to), slices = [];
      for (let k = 0; k < 6; k++) {
        for (const sign of [-1, 1]) {
          let last = null;
          for (const y of sp.slice(Q, k, sign)) if ('value' in y && y.pass === 'certify') last = y;
          slices.push({ value: last.value, stop: stop(last.stop) });
        }
      }
      return { pose: r.pose, u: r.u, stop: stop(r.stop), slices };
    });
  },
  walks({ targets, slices, space }) { // walks and slices from zero
    const sp = spaces[space];
    const w = targets.map((to) => { const r = sp.segment(sp.platform(), to); return { pose: r.pose, u: r.u, stop: stop(r.stop) }; });
    const s = slices.map(([axis, sign]) => {
      const out = {};
      for (const y of sp.slice(sp.platform(), axis, sign)) if ('value' in y) out[y.pass] = { value: y.value, stop: stop(y.stop) };
      return out;
    });
    return { walks: w, slices: s };
  },
  home({ z0s, space }) { // home.js tilt at each base
    const sp = spaces[space];
    return z0s.map((z0) => {
      const r = run(tilt(sp, sp.platform(), z0));
      return r.stop ? { z0, stop: stop(r.stop) } : { z0, cone: r.cone, area: r.area, reach: r.reach, worst: { phi: r.worst.phi, stop: stop(r.worst.stop) } };
    });
  },
};

const say = (o) => process.stdout.write(`${JSON.stringify(o)}\n`);
say({ ready: true, setupMs: performance.now() - t0, setupCpuMs: cpu() - c0 });
for await (const line of createInterface({ input: process.stdin })) {
  if (!line.trim()) continue;
  try {
    const { op, ...a } = JSON.parse(line);
    if (!ops[op]) throw new Error(`unknown op ${op}`);
    const t = performance.now(), c = cpu(), out = ops[op](a);
    say({ ms: performance.now() - t, cpuMs: cpu() - c, out });
  } catch (e) { say({ error: `${e.name}: ${e.message}` }); }
}
