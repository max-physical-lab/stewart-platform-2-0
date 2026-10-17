// The target a person steers (the control page's sliders): a platform that
// only ever holds feasible poses. goto(pose) walks it (space.js) from where
// it is toward the pose in straight hops of at most HOP, time-sliced (about
// `budget` ms of walking, then the page gets the thread back), so a joint
// limit or a collision stops it while the slider still moves; a newer goto
// takes over at the end of the current hop, and the hops of one target lie
// on one line. Whatever reads the target (the ghost, the collision report,
// the stream) reads this one state, on this one IK branch — the one reached
// continuously from zero (pose 0).
import { poseState } from '../kin/placement.js';
import { BUDGET, nextTick } from './tick.js';

export const HOP = [4, 4, 4, 2, 2, 2]; // mm, deg: longest straight hop before the target is read again

// onMove(state) after every hop; state = {pose, stop (what holds it short of
// the target, null: there), st (placement.js state), crankDeg}.
export function makeCursor(space, { onMove = () => {}, budget = BUDGET, yieldTo = nextTick,
  now = () => performance.now() } = {}) {
  const P = space.platform();
  const at = () => { const r = P.solve(P.last()); return { st: poseState(space.rig, r), crankDeg: r.crankDeg }; };
  let state = { pose: P.last(), stop: null, ...at() };
  let snap = P.save(); // P at `state`: mid-hop, P is half-way along a walk
  let target = P.last(), blocked = false, running = false, waiters = [];

  const there = () => P.last().every((x, k) => Math.abs(x - target[k]) < 1e-9);
  function hop() { // toward the target, at most HOP: on the line from here to it
    const from = P.last(), d = target.map((x, k) => x - from[k]);
    const s = Math.max(1, ...d.map((x, k) => Math.abs(x) / HOP[k]));
    return from.map((x, k) => x + d[k] / s);
  }
  async function loop() {
    running = true;
    let t0 = now(), failed = null;
    try {
      while (!blocked && !there()) {
        const aim = [...target], g = space.walk(P, hop());
        let r = g.next();
        while (!r.done) {
          if (now() - t0 > budget) { await new Promise(yieldTo); t0 = now(); }
          r = g.next();
        }
        // a stop holds it only for the target it was walking to
        blocked = Boolean(r.value.stop) && aim.every((x, k) => x === target[k]);
        state = { pose: P.last(), stop: r.value.stop, ...at() };
        snap = P.save();
        onMove(state);
      }
    } catch (e) {
      failed = e;
      P.restore(snap);
    } finally {
      running = false;
      for (const w of waiters.splice(0)) (failed ? w.reject(failed) : w.resolve(state));
    }
  }

  return {
    // Walk toward `pose`: resolves with the state where it settles, rejects
    // if a walk throws (the cursor stays at its last state).
    goto(pose) {
      if (pose.length !== 6 || !pose.every(Number.isFinite)) throw new Error(`cursor to [${pose}]: want 6 finite coordinates`);
      target = [...pose];
      blocked = false;
      const settled = new Promise((resolve, reject) => waiters.push({ resolve, reject }));
      if (!running) loop();
      return settled;
    },
    state: () => state,
    target: () => [...target],
    busy: () => running,
    // a platform at the cursor's state (pose and IK branch; a copy: read it at will)
    platform() { const Q = space.platform(); Q.restore(snap); return Q; },
  };
}
