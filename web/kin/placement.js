// Where every part is: part id -> {R,t} from its CAD placement, plus each
// leg's chain-body transforms (crank … mount), as the collider needs them.
// Gearbox pulleys (rig.legs[i].drive) turn about their own axes at gain ×
// the crank angle.
import { screw, T_ID } from './math.js';

function state(rig, plate, legT, legQ) {
  const place = new Map();
  for (const id of rig.frame) place.set(id, T_ID);
  for (const id of rig.platform.ids) place.set(id, plate);
  rig.legs.forEach((g, i) => rig.bodies.forEach((b, k) => {
    for (const id of g.bodies[b]) place.set(id, legT[i][k]);
  }));
  rig.legs.forEach((g, i) => g.drive?.groups.forEach(({ ids, point, dir, gain }) => {
    const T = screw(point, dir, gain * legQ[i][0]);
    for (const id of ids) place.set(id, T);
  }));
  return { place, legT, legQ };
}

// At a pose solved by makePlatform().solve (r.ok must be true).
export const poseState = (rig, r) => state(rig, r.plate,
  r.legs.map((l, i) => [...l.bodies.slice(0, 5), r.mounts[i]]), r.legs.map((l) => l.q));

// The CAD file as-is: every part where it was modeled (mounts unbolted).
export const cadState = (rig) => state(rig, T_ID, rig.legs.map(() => rig.bodies.map(() => T_ID)),
  rig.legs.map(() => rig.chain.map(() => 0)));
