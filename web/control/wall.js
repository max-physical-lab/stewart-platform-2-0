// Whether a Target slider's pose is sure to close without asking: inside the
// fresh wall of the one axis it moved along. The host's ranges reply
// ({type: ranges}, space/project.py ranges) certifies, per axis k, every pose
// on the segment from its target along k to [lo, hi] with the other five
// fixed: the fast wall's walk passes a sample only if its whole error ball
// (translations ≤ e, turns ≤ e/ρ) is feasible (the IK closes on the branch,
// every joint in range, every pair at its clearance), and consecutive
// samples' balls overlap on the segment. So a pose that differs from that
// target along k alone, within [lo, hi], is feasible on the home branch (the
// host's /api/place closes it: walked from the drag's last answer, host/rules/place.py
// `from`, or, if that way jumps, from pose 0); a refusal anyway (an
// implementation that disagrees) is still the host's word: target.js reverts.
// Any other pose (two axes off the target the walls are for: a
// second slider moved before its new walls came, an adopted or Home target;
// or no walls: none asked yet, refused) is not covered, and the host's
// /api/place answer decides (target.js). TOL ≪ e (1.5 mm, ρ 150: 0.57°): the
// ball covers it. Pure (tests/wall.test.mjs).
const TOL = 1e-9;

// walls: {pose, lo, hi} (absolute, 6 each: the target asked and the reply's
// intervals) or null; pose: 6 absolute.
export function inWall(walls, pose) {
  if (!walls)
    return false;
  const off = pose.flatMap((x, k) => (Math.abs(x - walls.pose[k]) > TOL ? [k] : []));
  if (off.length > 1)
    return false;
  return off.every((k) => walls.lo[k] - TOL <= pose[k] && pose[k] <= walls.hi[k] + TOL);
}
