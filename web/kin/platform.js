// Whole platform: pose -> per-leg joint vectors + body transforms.
// Pose = [x,y,z mm, roll,pitch,yaw deg] relative to the CAD home pose,
// rotating about the centroid of the six spherical-joint centers.
import { DEG, poseT } from './math.js';
import { makeLeg } from './leg.js';

const HOME = [0, 0, 0, 0, 0, 0];

export function makePlatform(rig) {
  const legs = rig.legs.map(makeLeg);
  const center = rig.platform.center;
  let qs = legs.map(() => [...HOME]); // branch tracking starts at home

  // Returns { ok, crankDeg[6], legs:[{q, ok, err, bodies:[T…]}], Tp }.
  // On failure the previous configuration is kept (no partial update).
  function solve(pose) {
    const Tp = poseT(pose, center);
    const res = legs.map((leg, i) => {
      const r = leg.solveQ(Tp, qs[i]);
      return { ...r, bodies: leg.forward(r.q) };
    });
    const ok = res.every((r) => r.ok);
    if (ok) qs = res.map((r) => r.q);
    return { ok, Tp, legs: res, crankDeg: res.map((r) => r.q[0] / DEG) };
  }

  const reset = () => { qs = legs.map(() => [...HOME]); };
  return { legs, center, solve, reset };
}
