// The one IK left in the browser: only the control page's Target ghost while the
// sliders are dragged (control/ghost.js; asking the host lagged too long) and the
// tests use it. The host's IK is space/ik.py, space/platform.py (pinned:
// tests/test_ik_parity.py); every other drawing is from the host's joints.
// Whole platform: pose -> per-leg joint vectors + body transforms.
// Pose = [x,y,z mm, roll,pitch,yaw deg] relative to zero (level plate, every
// crank at its CAD angle), rotating about the centroid of the six upper
// gimbal centers. Mounts are bolted to the plate: mount i sits at Tp·M_i,
// where M_i (rig.json legs[i].mount) takes it from its CAD placement to zero.
import { compose, DEG, poseT } from './math.js';
import { makeLeg } from './leg.js';

const ZERO = [0, 0, 0, 0, 0, 0];
// Branch tracking: if any joint would move more than this in one call, the
// pose step is subdivided.
const MAX_JOINT_STEP = 20 * DEG, MAX_DEPTH = 10;

const wrapAbs = (x) => Math.abs(Math.atan2(Math.sin(x), Math.cos(x)));
const T = ({ R, t }) => ({ R: R.flat(), t });

export function makePlatform(rig) {
  const legs = rig.legs.map(makeLeg);
  const mounts = rig.legs.map((g) => T(g.mount));
  const home = T(rig.platform.home), center = rig.platform.center;

  function attempt(pose, prev, branches) {
    const Tp = poseT(pose, center);
    const res = legs.map((leg, i) => leg.solveQ(compose(Tp, mounts[i]), prev[i], branches?.[i]));
    return { Tp, res, ok: res.every((r) => r.ok) };
  }

  // Home branch: the IK solution nearest the CAD joint state (q = 0); each
  // leg's crank branch is then kept by name (leg.js solveQ).
  const first = attempt(ZERO, legs.map(() => [0, 0, 0, 0, 0, 0]));
  if (!first.ok) throw new Error('pose zero does not close every leg');
  const homeQ = first.res.map((r) => r.q), branches = first.res.map((r) => r.branch); // fixed for good
  let qs, last;
  const reset = () => { qs = homeQ.map((q) => [...q]); last = [...ZERO]; };
  reset();

  const report = (ok, Tp, res) => ({
    ok, Tp, plate: compose(Tp, home), mounts: mounts.map((M) => compose(Tp, M)),
    crankDeg: qs.map((q) => q[0] / DEG),
    legs: res.map((r, i) => ({ ...r, q: [...qs[i]], bodies: legs[i].forward(qs[i]) })),
  });

  // Walk to `pose`, halving the step while any joint would jump more than
  // MAX_JOINT_STEP or a crank passes close to its branch point (flip).
  // Returns null on success, else the failing attempt.
  function walk(pose, depth) {
    const a = attempt(pose, qs, branches);
    if (!a.ok) return a;
    const bad = a.res.map((r, i) => r.flip || Math.max(...r.q.map((x, k) => wrapAbs(x - qs[i][k]))) > MAX_JOINT_STEP);
    if (bad.some(Boolean)) {
      if (depth >= MAX_DEPTH) { // likely a branch flip: fail the legs that jumped
        return { ...a, ok: false, res: a.res.map((r, i) => (bad[i] ? { ...r, ok: false, jump: true } : r)) };
      }
      const fail = walk(pose.map((x, i) => (x + last[i]) / 2), depth + 1);
      return fail ?? walk(pose, depth + 1);
    }
    qs = a.res.map((r) => [...r.q]);
    last = [...pose];
    return null;
  }

  // Returns { ok, crankDeg[6], plate, mounts[6], legs:[{q, ok, bodies:[T…]}], Tp }.
  // Transactional: on failure nothing changes (q, bodies, crankDeg report the
  // kept state) and legs[i].ok marks the legs that failed on the way.
  function solve(pose) {
    const kept = { qs, last };
    const fail = walk(pose, 0);
    if (!fail) return report(true, poseT(pose, center), legs.map(() => ({ ok: true })));
    ({ qs, last } = kept);
    return report(false, poseT(last, center), fail.res);
  }

  // The tracked state (branch and pose): probe ahead with solve(), then come
  // back without walking again from zero.
  const save = () => ({ qs: qs.map((q) => [...q]), last: [...last] });
  const restore = (s) => { qs = s.qs.map((q) => [...q]); last = [...s.last]; };

  return { legs, center, mounts, home, solve, reset, save, restore,
    last: () => [...last], lastQ: () => qs.map((q) => [...q]), branches: () => [...branches] };
}
