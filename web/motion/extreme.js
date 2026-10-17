// One extreme of the motion space, certified (design/space_worker.mjs runs it
// per task). Three passes (extent.js): the kinematic climb (IK and tables);
// with the meshes at the scan step, its path walked again and the climb
// continued from wherever that stops; then the whole path walked at the
// certify step, so the extreme is reached without stepping over a contact.
// A seed (a path from zero: a symmetric image of another task's, symmetry.js,
// or an explorer's) takes the kinematic climb's place and is always climbed
// on from where its walk ends — a walk that reaches the seed's end clean is a
// transplanted pose, not a result.
// -> {value, pose, crankDeg, stop, path (certified, from zero), passes}
// Dependency-free, like extent.js.
import { DEG } from '../kin/math.js';
import { axisObjective, climb, crankObjective, follow, run } from './extent.js';
import { SCAN } from './space.js';

export function extreme(space, { kind, index, sign }, seed = null) {
  const obj = kind === 'axis' ? axisObjective(index, sign) : crankObjective(index, sign);
  const P = space.platform();
  const kin = seed ? { path: seed, value: NaN, stop: null } : run(climb(space, P, obj, { meshes: false }));
  P.reset();
  const scan = { step: SCAN };
  const f = run(follow(space, P, kin.path, scan));
  let path = [...kin.path.slice(0, f.reached + 1), f.pose], mesh = kin;
  if (seed || f.reached < kin.path.length - 1 || f.stop) { // the meshes cut the kinematic optimum off (or a seed: climb on)
    mesh = run(climb(space, P, obj, scan));
    path = [...path, ...mesh.path.slice(1)];
  }
  P.reset();
  let c = run(follow(space, P, path)); // at the space's certify step
  let certified = path;
  if (c.stop || c.reached < path.length - 1) { // the scan stepped over something: climb on at the certify step
    const fine = run(climb(space, P, obj, { h0: 5 }));
    certified = [...path.slice(0, c.reached + 1), c.pose, ...fine.path.slice(1)];
    c = { stop: fine.stop ?? c.stop };
  }
  const value = obj.value(P);
  return {
    value: sign * value, pose: P.last(), crankDeg: P.lastQ().map((q) => q[0] / DEG), path: certified,
    stop: c.stop ?? mesh.stop,
    passes: { kinematic: sign * kin.value, mesh: sign * mesh.value, certified: sign * value },
  };
}
