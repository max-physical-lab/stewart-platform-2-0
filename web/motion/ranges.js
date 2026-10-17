// How far each pose axis can move from a pose with the other five held
// (space.js slice), for coupled slider tracks: the kinematic ends of all
// twelve directions first (IK and tables: 1–9 ms each), then the meshes one
// direction at a time in the caller's order — time-sliced, and dropped as
// soon as a new pose arrives.
//   onEnd({axis, sign, pass: 'kinematic' | 'scan' | 'certify', value, stop})
//   onProgress({axis, sign, at}) while the meshes walk a direction
// update(P, order): restart from platform P's pose and branch (copied);
// order: [[axis, sign], …] for the mesh passes (default: x−, x+, y−, …).
// The promise it returns settles when that run ends (rejects if it throws).
import { BUDGET, nextTick } from './tick.js';

const ALL = [0, 1, 2, 3, 4, 5].flatMap((axis) => [[axis, -1], [axis, 1]]);

export function makeRanges(space, { onEnd = () => {}, onProgress = () => {}, budget = BUDGET,
  yieldTo = nextTick, now = () => performance.now() } = {}) {
  let gen = 0; // a newer update() or cancel() ends the older run at its next event

  async function run(my, Q, order) {
    let t0 = now();
    const live = async () => { // false: this run is over
      if (my !== gen) return false;
      if (now() - t0 > budget) {
        await new Promise(yieldTo);
        t0 = now();
      }
      return my === gen;
    };
    const open = new Map(); // every direction at its kinematic end, its generator kept for the meshes
    try {
      for (const [axis, sign] of ALL) {
        const g = space.slice(Q, axis, sign);
        open.set(`${axis},${sign}`, g);
        let r = g.next();
        while (!r.done && !('value' in r.value)) r = g.next();
        if (r.done) continue;
        onEnd({ axis, sign, ...r.value });
        if (!(await live())) return;
      }
      for (const [axis, sign] of order) {
        const g = open.get(`${axis},${sign}`);
        if (!g) continue;
        for (let r = g.next(); !r.done; r = g.next()) {
          if ('value' in r.value) onEnd({ axis, sign, ...r.value });
          else onProgress({ axis, sign, at: r.value.at });
          if (!(await live())) return;
        }
      }
    } finally {
      for (const g of open.values()) g.return();
    }
  }

  return {
    update(P, order = ALL) {
      const my = ++gen, Q = space.platform();
      Q.restore(P.save());
      return run(my, Q, order);
    },
    cancel() { gen++; },
  };
}
