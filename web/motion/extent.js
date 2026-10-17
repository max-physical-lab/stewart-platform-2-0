// Extremes of the motion space (design/space.mjs → motion_space.json): the
// largest value of an objective over the poses reachable from zero (pose 0), by a
// pattern search that slides along the boundary — a local optimum, so a
// lower bound of the true extreme. From the current pose p:
// push along the objective's gradient while it improves; then for each pose
// coordinate and sign, slide h along it and push again, keeping the first
// that ends higher — straight along the coordinate, else also backing away
// from the objective (a boundary that bulges across the slide stops a straight
// one within millimetres); when none does, h halves. Every move is a walk
// (space.js), so the optimum is reached continuously from zero on the
// tracked IK branch, and the path to it is kept (a pass with the meshes
// re-walks the kinematic optimum's path before searching on its own).
// A generator: yields after each walk (time slicing); `run` finishes it.
import { DEG } from '../kin/math.js';

const UNIT = [1, 1, 1, 0.5, 0.5, 0.5]; // mm, deg per step unit: h = 10 -> 10 mm, 5°
const GAIN = 1e-3; // objective units per step unit: a move of h that gains less than GAIN·h is none
const D = 1e-3; // numeric gradient step (units)

// Objectives over the platform P at its pose: value() and grad() (per unit).
export const axisObjective = (axis, sign) => ({
  value: (P) => sign * P.last()[axis],
  grad: () => UNIT.map((u, k) => (k === axis ? sign * u : 0)),
});
export function crankObjective(leg, sign) {
  const value = (P) => sign * P.lastQ()[leg][0] / DEG;
  return {
    value,
    grad(P) { // per unit (D units apart); one-sided where the other side is out of reach
      const s = P.save(), p = P.last(), f0 = value(P);
      return UNIT.map((u, k) => {
        for (const d of [D, -D]) {
          const r = P.solve(p.map((x, i) => (i === k ? x + d * u : x)));
          P.restore(s);
          if (r.ok) return ((sign * r.crankDeg[leg] - f0) / d);
        }
        return 0;
      });
    },
  };
}

export const run = (g) => { let r = g.next(); while (!r.done) r = g.next(); return r.value; };

// Climb `obj` from P's pose: {value, pose, stop, path} (path: the poses
// walked through, from the start). opts: h0, hmin (units), walk options
// (step, meshes) for every move. P ends at the optimum.
export function* climb(space, P, obj, { h0 = 10, hmin = 0.5, ...opts } = {}) {
  const path = [P.last()];
  let best = obj.value(P), stop = null;
  const move = function* (d, h) { // walk from P's pose toward d·h units
    const from = P.last(), n = Math.hypot(...d);
    if (n < 1e-12) return null;
    const res = yield* space.walk(P, from.map((x, k) => x + (d[k] / n) * h * UNIT[k]), opts);
    yield;
    return res;
  };
  const push = function* (h) { // along the gradient while it improves (step doubling)
    let gained = false, last = null;
    const ends = []; // each kept move's end: the path is these straight walks
    for (let s = h; s <= 1e3; s *= 2) {
      const before = P.save(), v0 = obj.value(P);
      const res = yield* move(obj.grad(P), s);
      if (!res || obj.value(P) <= v0 + GAIN * h) { P.restore(before); break; }
      gained = true; last = res.stop;
      ends.push(P.last());
      if (res.stop) break; // at the boundary
    }
    return { gained, stop: last, ends };
  };
  const first = yield* push(h0);
  if (first.gained) { best = obj.value(P); stop = first.stop; path.push(...first.ends); }
  for (let h = h0; h >= hmin; h /= 2) {
    for (let improved = true; improved;) {
      improved = false;
      for (let k = 0; k < 6 && !improved; k++) {
        for (const [sign, back] of [[1, 0], [-1, 0], [1, 1], [-1, 1]]) {
          const start = P.save(), g = back ? obj.grad(P) : null, gn = g ? Math.hypot(...g) : 0;
          if (back && gn < 1e-12) continue;
          // along the coordinate; `back`: also away from the objective (a boundary that bulges into the slide)
          const slid = yield* move(UNIT.map((_, i) => (i === k ? sign : 0) - (back ? g[i] / gn : 0)), h);
          const mid = P.last();
          const p = yield* push(h);
          if (slid && obj.value(P) > best + GAIN * h) {
            best = obj.value(P);
            stop = p.stop ?? slid.stop;
            path.push(mid, ...p.ends);
            improved = true;
            break;
          }
          P.restore(start);
        }
      }
    }
  }
  return { value: best, pose: P.last(), stop, path };
}

// Walk `path` (from P's pose, its first point): the last pose reached and
// its index. opts: walk options.
export function* follow(space, P, path, opts = {}) {
  for (let i = 1; i < path.length; i++) {
    const res = yield* space.walk(P, path[i], opts);
    if (res.stop || res.u < 1) return { reached: i - 1, stop: res.stop, pose: P.last() };
  }
  return { reached: path.length - 1, stop: null, pose: P.last() };
}
