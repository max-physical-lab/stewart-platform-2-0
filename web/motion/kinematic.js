// The kinematic side of the motion space (space.js): what needs no meshes.
// Dependency-free, so workers (sim/live.js) and node use it as it is.
//   IK closes on the tracked branch (kin/platform.js, no branch jump)
//   every joint inside its swept range, and every partner range
//   (collide/limits.js, joint_limits.json)
// A stop (the violation that ends a move) is {type, …}:
//   reach | branch  {legs}            the closed-form IK has no solution / flips
//   joint           {leg, joint, qDeg, limitDeg, a, b, partner?}
//   collision | clearance {kind, a, b} (space.js, from the meshes)
//   singular        {moved}           (space.js: a step under the tolerance moves a part more than its step)

export const CLEAR = 1.5; // mm: least clearance between parts that do not touch by design (deliberate gaps are 2 mm)

// Solve `pose` on P's tracked branch -> {r, stop}. stop null: every
// kinematic constraint holds and P is at pose; else P is where it was.
// partners: false = the joint tables only (the partner ranges hold at the
// margin they were swept with).
export function kinematic(P, pose, limits, { partners = true } = {}) {
  const saved = P.save(), r = P.solve(pose);
  if (!r.ok) {
    const legs = r.legs.flatMap((l, i) => (l.ok ? [] : [i]));
    return { r, stop: { type: r.legs.some((l) => l.jump) ? 'branch' : 'reach', legs } };
  }
  const [j] = limits ? limits.violations(r.legs.map((l) => l.q), { partners }) : [];
  if (!j) return { r, stop: null };
  P.restore(saved);
  return { r, stop: { type: 'joint', ...j } };
}

// 'legs/leg_1/rod/end_plate_a' -> 'L1 rod/end_plate_a'
const part = (name) => name.replace(/^legs\/leg_(\d+)\//, 'L$1 ');

// One line naming what a stop is.
export function stopText(s) {
  if (!s) return 'free';
  if (s.type === 'reach') return `out of reach (leg ${s.legs.join(', ')})`;
  if (s.type === 'branch') return `IK branch flips (leg ${s.legs.join(', ')})`;
  if (s.type === 'singular') return `near a singularity (parts move ${s.moved.toFixed(1)} mm in a step under the tolerance)`;
  if (s.type === 'joint') {
    const what = s.partner ? 'clearance' : 'limit';
    return `L${s.leg} ${s.joint} ${what} ${s.limitDeg.toFixed(1)}° (${part(s.a)} × ${part(s.b)})`;
  }
  return `${s.type} ${part(s.a)} × ${part(s.b)}`;
}
