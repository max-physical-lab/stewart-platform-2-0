// Which part pairs can collide, and what decides them (engine.js, limits.js).
//
// Every part belongs to a rigid body of the mechanism: S, everything that
// does not move (the frame and every leg's drive), P, the plate with every
// mount bolted to it, or a leg's chain body 1…5 (crank … fork). A pair's
// relative DOF is the number of joints on the shortest path between its two
// bodies through the closed chains (leg i: S –A– crank –Rc– crank_yoke –R1–
// rod –Rr– rod_yoke –R2– fork –R3– P):
//   0  rigid (mount–mount): decided once, it never changes
//   1  one joint moves it: adjacent bodies (the joint's swept range,
//      joint_limits.json table) and the partners — a crank against any
//      static part (A), a fork against the plate or any mount (R3) — swept
//      the same way (joint_limits.json partners)
//   ≥2 the meshes decide, at every state

// part -> {leg, chain, group}. chain 0 = the leg's static drive, 1… = the
// rig's moving bodies (crank … mount); membership comes from the rig (the
// gearbox output, named under drive/, turns with the crank).
export function classifier(rig) {
  const body = new Map();
  rig.legs.forEach((g, leg) => rig.bodies.forEach((b, k) => {
    for (const id of g.bodies[b]) body.set(id, { leg, chain: k + 1 });
  }));
  const last = rig.bodies.length;
  return (id, name) => {
    const m = body.get(id);
    if (m) return { ...m, group: m.chain === last ? 'platform' : `L${m.leg}B${m.chain}` };
    const drive = /^legs\/leg_(\d+)\/drive\//.exec(name);
    if (drive) return { leg: +drive[1], chain: 0, group: 'static' };
    if (name.startsWith('legs/')) throw new Error(`leg part outside the rig: ${name}`);
    return { leg: -1, chain: -1, group: name.startsWith('platform/') ? 'platform' : 'static' };
  };
}

export function pairKind(a, b) {
  if (a.group === b.group) {
    return a.group === 'platform' && a.leg >= 0 && b.leg >= 0 && a.leg !== b.leg ? 'mount-mount' : null;
  }
  if (a.leg >= 0 && a.leg === b.leg) return 'self'; // incl. the leg's own drive
  if (a.group === 'static' && b.group === 'static') return null;
  const legA = a.chain >= 1, legB = b.chain >= 1;
  if (legA && legB) return 'leg-leg';
  if (!legA && !legB) return 'plate-frame';
  return (legA ? b : a).group === 'platform' ? 'leg-plate' : 'leg-frame';
}

// Body on the path graph: 0 = S, P = rig.bodies.length (6: the mount, the
// last chain body, is bolted to the plate), 1…P−1 = the leg's own chain body.
const node = (p, P) => (p.group === 'static' ? 0 : p.group === 'platform' ? P : p.chain);

// Relative DOF of two classified parts (see the header).
export function relDof(a, b, rig) {
  const P = rig.bodies.length, x = node(a, P), y = node(b, P);
  if (x === y && (x === 0 || x === P)) return 0;
  const ends = (n) => n === 0 || n === P;
  if (ends(x) && ends(y)) return P; // S to P: the whole pose
  if (ends(x) || ends(y)) {
    const [end, c] = ends(x) ? [x, y] : [y, x];
    return end === 0 ? c : P - c;
  }
  if (a.leg === b.leg) return Math.abs(x - y);
  return Math.min(x + y, 2 * P - x - y); // through S or through P
}

// The joint that alone moves a one-DOF pair: {leg, joint (chain index),
// adjacent} or null. Adjacent = the two bodies the joint links (contact in
// its bearing zone is by design); otherwise a partner pair.
export function decider(a, b, rig) {
  if (relDof(a, b, rig) !== 1) return null;
  const P = rig.bodies.length, x = node(a, P), y = node(b, P);
  if (a.leg >= 0 && a.leg === b.leg && Math.abs(a.chain - b.chain) === 1) {
    return { leg: a.leg, joint: Math.min(a.chain, b.chain), adjacent: true };
  }
  const moving = x === 0 || x === P ? b : a; // the leg body of the pair
  return { leg: moving.leg, joint: node(moving, P) === 1 ? 0 : P - 1, adjacent: false };
}
