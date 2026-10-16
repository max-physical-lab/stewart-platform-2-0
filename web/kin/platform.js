// Whole platform: pose -> per-leg joint vectors + body transforms.
// Pose = [x,y,z mm, roll,pitch,yaw deg] relative to home (level plate, every
// crank at its CAD angle), rotating about the centroid of the six upper
// gimbal centers. Mounts are bolted to the plate: mount i sits at Tp·M_i,
// where M_i (rig.json legs[i].mount) takes it from its CAD placement to home.
import { compose, DEG, poseT } from './math.js';
import { makeLeg } from './leg.js';

const HOME = [0, 0, 0, 0, 0, 0];
// Branch tracking: if any joint would move more than this in one call, the
// pose step is subdivided.
const MAX_JOINT_STEP = 20 * DEG, MAX_DEPTH = 10;

const wrapAbs = (x) => Math.abs(Math.atan2(Math.sin(x), Math.cos(x)));
const T = ({ R, t }) => ({ R: R.flat(), t });

export function makePlatform(rig) {
  const legs = rig.legs.map(makeLeg);
  const mounts = rig.legs.map((g) => T(g.mount));
  const home = T(rig.platform.home), center = rig.platform.center;

  function attempt(pose, prev) {
    const Tp = poseT(pose, center);
    const res = legs.map((leg, i) => leg.solveQ(compose(Tp, mounts[i]), prev[i]));
    return { Tp, res, ok: res.every((r) => r.ok) };
  }

  // Home branch: the IK solution nearest the CAD joint state (q = 0).
  const first = attempt(HOME, legs.map(() => [0, 0, 0, 0, 0, 0]));
  if (!first.ok) throw new Error('home pose does not close every leg');
  const homeQ = first.res.map((r) => r.q);
  let qs, last;
  const reset = () => { qs = homeQ.map((q) => [...q]); last = [...HOME]; };
  reset();

  const report = (ok, Tp, res) => ({
    ok, Tp, plate: compose(Tp, home), mounts: mounts.map((M) => compose(Tp, M)),
    crankDeg: qs.map((q) => q[0] / DEG),
    legs: res.map((r, i) => ({ ...r, q: [...qs[i]], bodies: legs[i].forward(qs[i]) })),
  });

  // Returns { ok, crankDeg[6], plate, mounts[6], legs:[{q, ok, bodies:[T…]}], Tp }.
  // On failure nothing changes: q, bodies and crankDeg report the kept state.
  function solve(pose, depth = 0) {
    const a = attempt(pose, qs);
    if (!a.ok) return report(false, poseT(last, center), a.res);
    const jump = Math.max(...a.res.flatMap((r, i) => r.q.map((x, k) => wrapAbs(x - qs[i][k]))));
    if (jump > MAX_JOINT_STEP && depth < MAX_DEPTH) {
      const mid = pose.map((x, i) => (x + last[i]) / 2);
      if (!solve(mid, depth + 1).ok) return report(false, poseT(last, center), a.res);
      return solve(pose, depth + 1);
    }
    qs = a.res.map((r) => [...r.q]);
    last = [...pose];
    return report(true, a.Tp, a.res);
  }

  return { legs, center, homeQ, solve, reset, last: () => [...last] };
}
