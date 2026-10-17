// The kinematic side of the motion space (space.js): what needs no meshes.
// Dependency-free, so workers (design/space_worker.mjs) and node use it as it is.
//   IK closes on the tracked branch (kin/platform.js, no branch jump)
//   every joint inside its swept range, and every partner range
//   (collide/limits.js, joint_limits.json)
// With the operational error (error.js) every pose of its ball must pass.
// A stop (the violation that ends a move) is {type, …}:
//   reach | branch  {legs, within?}   the closed-form IK has no solution / flips (within: somewhere in the error ball)
//   joint           {leg, joint, qDeg, limitDeg, slackDeg, a, b, partner?}
//   collision | clearance {kind, a, b, need?} (space.js, from the meshes; need: the margin plus the error's share)
//   singular        {moved}           (space.js: a step under the tolerance moves a part more than its step)
import { slack } from './error.js';

export const CLEAR = 1.5; // mm: least clearance between parts that do not touch by design (deliberate gaps are 2 mm)

// Solve `pose` on P's tracked branch -> {r, stop, dq, ext}. stop null: every
// kinematic constraint holds and P is at pose (dq, ext: error.js slack, with
// err); else P is where it was. partners: false = the joint tables only
// (the partner ranges hold at the margin they were swept with).
export function kinematic(P, pose, limits, { partners = true, err = null } = {}) {
  const saved = P.save(), r = P.solve(pose);
  if (!r.ok) {
    const legs = r.legs.flatMap((l, i) => (l.ok ? [] : [i]));
    return { r, stop: { type: r.legs.some((l) => l.jump) ? 'branch' : 'reach', legs } };
  }
  const s = err ? slack(P, err) : { dq: null };
  const [j] = s.stop ? [] : limits ? limits.violations(r.legs.map((l) => l.q), { partners, slack: s.dq }) : [];
  if (!s.stop && !j) return { r, stop: null, dq: s.dq, ext: s.ext };
  P.restore(saved);
  return { r, stop: s.stop ?? { type: 'joint', ...j } };
}

// 'legs/leg_1/rod/end_plate_a' -> 'L1 rod/end_plate_a'
const part = (name) => name.replace(/^legs\/leg_(\d+)\//, 'L$1 ');

// One line naming what a stop is.
export function stopText(s) {
  if (!s) return 'free';
  const within = s.within ? ` within the ${s.within} mm error` : '';
  if (s.type === 'reach') return `out of reach${within} (leg ${s.legs.join(', ')})`;
  if (s.type === 'branch') return `IK branch flips${within} (leg ${s.legs.join(', ')})`;
  if (s.type === 'singular') return `near a singularity (parts move ${s.moved.toFixed(1)} mm in a step under the tolerance)`;
  if (s.type === 'joint') {
    const what = s.partner ? 'clearance' : 'limit', less = s.slackDeg > 0 ? ` − ${s.slackDeg.toFixed(1)}° error` : '';
    return `L${s.leg} ${s.joint} ${what} ${s.limitDeg.toFixed(1)}°${less} (${part(s.a)} × ${part(s.b)})`;
  }
  return `${s.type} ${part(s.a)} × ${part(s.b)}${s.need ? ` (needs ${s.need.toFixed(1)} mm with the error)` : ''}`;
}
