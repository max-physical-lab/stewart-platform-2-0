// Home: the pose the platform rests at between motions — where it has the
// most room to tilt (roll and pitch: what a balanced ball and an aimed
// camera need). The CAD pose, pose 0 ("zero"), is only the coordinates'
// origin and the IK branch's reference. By the legs' three-fold symmetry
// home is (0, 0, z0, 0, 0, 0) — measured, not assumed: bases off the axis
// (x0, y0 = ±5 mm) tilted less — with z0 maximizing the tilt cone: the
// largest t such that every direction φ reaches the tilt t·(cos φ, sin φ)
// (roll, pitch) from the base, walked through the motion space; among bases
// within TIE of the best cone, the largest tilt area wins (the cone is flat
// over tens of mm of z0 where one pair of parts binds it).
//   tilt(space, P, z0, {xy}): a generator (yields as its walks do, and the
//     direction's index after each direction) -> {z0, cone, area, reach:
//     [deg per direction], worst: {phi, stop}}, P back at the base (also if
//     abandoned after reaching it; abandoned on the way there, P back where
//     it started), or {z0, stop} if the base itself cannot be reached, P
//     where that walk stopped. xy = [x0, y0]: an off-axis base (the
//     measurement behind (0, 0)), mm.
//   best(rows): the home among measured bases.
export const DIRECTIONS = 24;
export const TIE = 0.1; // deg of cone
const REACH = 60; // deg: past every tilt the joints allow

export function* tilt(space, P, z0, { directions = DIRECTIONS, xy = [0, 0] } = {}) {
  const b = yield* space.walk(P, [...xy, z0, 0, 0, 0]);
  if (b.stop) return { z0, stop: b.stop };
  const s0 = P.save(), reach = [];
  let worst = { t: Infinity };
  try {
    for (let i = 0; i < directions; i++) {
      const phi = (2 * Math.PI * i) / directions;
      P.restore(s0);
      const w = yield* space.walk(P, [...xy, z0, REACH * Math.cos(phi), REACH * Math.sin(phi), 0]);
      const t = Math.hypot(w.pose[3], w.pose[4]);
      reach.push(t);
      if (t < worst.t) worst = { t, phi: (360 * i) / directions, stop: w.stop };
      yield i;
    }
  } finally { P.restore(s0); }
  const area = (reach.reduce((a, t) => a + t * t, 0) * Math.PI) / directions; // ∫ t²/2 dφ, deg²
  return { z0, cone: worst.t, area, reach, worst: { phi: worst.phi, stop: worst.stop } };
}

export function best(rows) {
  const ok = rows.filter((r) => !r.stop);
  if (!ok.length) throw new Error('home: no base reachable');
  const top = Math.max(...ok.map((r) => r.cone));
  return ok.filter((r) => r.cone >= top - TIE).reduce((a, r) => (r.area > a.area ? r : a));
}
