// Whole platform: pose -> per-leg joint vectors + body transforms.
// Pose = [x,y,z mm, roll,pitch,yaw deg] relative to the CAD home pose,
// rotating about the centroid of the six spherical-joint centers.
import { DEG, poseT } from './math.js';
import { makeLeg } from './leg.js';

const HOME = [0, 0, 0, 0, 0, 0];
// Branch tracking needs small steps near the gimbal lock: if any joint would
// move more than this in one call, the pose step is subdivided.
const MAX_JOINT_STEP = 20 * DEG, MAX_DEPTH = 10;

const wrapAbs = (x) => Math.abs(Math.atan2(Math.sin(x), Math.cos(x)));

export function makePlatform(rig) {
  const legs = rig.legs.map(makeLeg);
  const center = rig.platform.center;
  let qs = legs.map(() => [...HOME]);
  let last = [...HOME];

  function attempt(pose) {
    const Tp = poseT(pose, center);
    const res = legs.map((leg, i) => leg.solveQ(Tp, qs[i]));
    return { Tp, res, ok: res.every((r) => r.ok) };
  }

  function commit(pose, a) {
    qs = a.res.map((r) => [...r.q]);
    last = [...pose];
  }

  // Returns { ok, crankDeg[6], legs:[{q, ok, bodies:[T…]}], Tp }.
  // On failure nothing changes and crankDeg reports the kept state.
  function solve(pose, depth = 0) {
    const a = attempt(pose);
    if (!a.ok) {
      return { ok: false, Tp: a.Tp, crankDeg: qs.map((q) => q[0] / DEG),
        legs: a.res.map((r, i) => ({ ...r, bodies: legs[i].forward(qs[i]) })) };
    }
    const jump = Math.max(...a.res.flatMap((r, i) => r.q.map((x, k) => wrapAbs(x - qs[i][k]))));
    if (jump > MAX_JOINT_STEP && depth < MAX_DEPTH) {
      const mid = pose.map((x, i) => (x + last[i]) / 2);
      if (solve(mid, depth + 1).ok) return solve(pose, depth + 1);
    }
    commit(pose, a);
    return { ok: true, Tp: a.Tp, crankDeg: qs.map((q) => q[0] / DEG),
      legs: a.res.map((r, i) => ({ ...r, q: [...qs[i]], bodies: legs[i].forward(qs[i]) })) };
  }

  const reset = () => { qs = legs.map(() => [...HOME]); last = [...HOME]; };
  return { legs, center, solve, reset };
}
