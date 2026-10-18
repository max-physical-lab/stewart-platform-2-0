// The machine's symmetry: the legs sit 3-fold about the plate's axis (rotation
// by 120°: legs 0→2→4 and 1→3→5) and in mirror pairs across x = 0 (0↔1, 2↔5,
// 3↔4). The poses and cranks of one are the poses and cranks of another, so a
// pose the search found for one leg is a start for the others
// (design/space.mjs: the extremes are local optima; a task that stalls where
// its image under a symmetry did not is started from that image).
// A symmetry g maps a pose to g.pose(p); leg i's crank angle there is
// g.crank × the angle of the leg g.leg maps back to i at p (crankAt).
// Dependency-free (kin/math.js). `rig` is rig.json's.
// OUTDATED, a reference for the parity gate only: space/symmetry.py leaves out a
// symmetry the CAD does not have (this throws) and signs each leg's crank by its
// axis (this by the mirror alone).
import { DEG, eulerOf, mul3, mv3, norm, poseT, rot, sub, tr3 } from '../kin/math.js';

const MIRROR = [-1, 0, 0, 0, 1, 0, 0, 0, 1];

export function symmetries(rig) {
  const { center } = rig.platform, legs = rig.legs.map((l) => l.joints[0]); // each leg's crank axis A
  const out = [];
  for (const mirror of [false, true]) {
    for (const k of [0, 1, 2]) {
      const Q = mul3(rot([0, 0, 1], k * 120 * DEG), mirror ? MIRROR : [1, 0, 0, 0, 1, 0, 0, 0, 1]);
      const leg = legs.map((a) => {
        const p = mv3(Q, a.point), d = mv3(Q, a.dir);
        // the axis passes through p along d (a line: either way along it)
        const j = legs.findIndex((b) => {
          const s = sub(p, b.point), c = [s[1] * b.dir[2] - s[2] * b.dir[1], s[2] * b.dir[0] - s[0] * b.dir[2], s[0] * b.dir[1] - s[1] * b.dir[0]];
          return norm(c) < 1e-3 && Math.abs(Math.abs(d[0] * b.dir[0] + d[1] * b.dir[1] + d[2] * b.dir[2]) - 1) < 1e-6;
        });
        if (j < 0) throw new Error(`symmetry (mirror ${mirror}, ${k * 120}°): leg axis does not map onto a leg's`);
        return j;
      });
      out.push({
        name: `${mirror ? 'mirror ' : ''}${k * 120}°`, mirror, leg, crank: mirror ? -1 : 1,
        pose(pose) {
          const R = poseT(pose, center).R;
          return [...mv3(Q, pose.slice(0, 3)), ...eulerOf(mul3(Q, mul3(R, tr3(Q))))];
        },
      });
    }
  }
  return out;
}

// leg i's crank angle (deg) at g's image of a pose where leg j has q[j]
export function crankAt(g, q, i) {
  return g.crank * q[g.leg.indexOf(i)];
}
