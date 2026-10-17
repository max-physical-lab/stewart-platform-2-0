// How far each pose axis can move from a pose with the other five held
// (space.js slice), for coupled slider tracks: the kinematic ends of all
// twelve directions first (IK and tables: about a millisecond each), then
// the certified ends (meshes) one direction at a time in the caller's order
// — time-sliced, and dropped as soon as a new pose arrives.
//   onEnd({axis, sign, pass: 'kinematic' | 'certify', value, stop})
//   onProgress({axis, sign, at}) while the meshes walk a direction
// update(P, order): restart from platform P's pose and branch (copied);
// order: [[axis, sign], …] for the certified pass (default: x−, x+, y−, …).
const BUDGET = 8; // ms per slice
const ALL = [0, 1, 2, 3, 4, 5].flatMap((axis) => [[axis, -1], [axis, 1]]);
const nextTick = (f) => setTimeout(f, 0);

export function makeRanges(space, { onEnd = () => {}, onProgress = () => {}, onError = (e) => { throw e; },
  budget = BUDGET, yieldTo = nextTick, now = () => performance.now() } = {}) {
  let gen = 0; // a newer update() ends the older run at its next slice

  async function run(my, Q, order) {
    let t0 = now();
    const pause = async () => {
      if (now() - t0 <= budget) return true;
      await new Promise(yieldTo);
      t0 = now();
      return my === gen;
    };
    // every direction to its kinematic end, its generator kept for the meshes
    const open = new Map();
    for (const [axis, sign] of ALL) {
      const g = space.slice(Q, axis, sign);
      let r = g.next();
      while (!r.done && !('value' in r.value)) r = g.next();
      if (r.done) continue;
      onEnd({ axis, sign, ...r.value });
      open.set(`${axis},${sign}`, g);
      if (!(await pause())) return;
    }
    for (const [axis, sign] of order) {
      const g = open.get(`${axis},${sign}`);
      if (!g) continue;
      for (let r = g.next(); !r.done; r = g.next()) {
        if ('value' in r.value) onEnd({ axis, sign, ...r.value });
        else onProgress({ axis, sign, at: r.value.at });
        if (!(await pause())) { g.return(); return; }
      }
    }
  }

  return {
    update(P, order = ALL) {
      const my = ++gen, Q = space.platform();
      Q.restore(P.save());
      return run(my, Q, order).catch(onError);
    },
    cancel() { gen++; },
  };
}
