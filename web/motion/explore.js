// A random tree over the motion space: n walks, each from a random node of the
// tree toward a random pose (a Gaussian step, 0.3–3× its scale), stopped where
// the space ends it. Coarse and uncertified (scan-step meshes), but it goes
// where a climb's pattern search does not: the nodes farthest for each of the 24
// objectives (axis ±, crank ±) seed climbs (design/space.mjs), and its crank
// angles are a witness for the crank envelope (tests/space.test.mjs).
// Deterministic in `seed`. Dependency-free, like extent.js.
import { DEG } from '../kin/math.js';
import { SCAN } from './space.js';

const SPREAD = [40, 40, 40, 15, 15, 15]; // mm, deg: one standard deviation at scale 1

// -> {nodes: every node {pose, crankDeg, parent}, best: the indices of the best
// node per objective}; pathTo(nodes, k): the poses from zero to node k
export function explore(space, { n, seed, step = SCAN }) {
  let s = seed >>> 0;
  const rnd = () => ((s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 2 ** 32);
  const gauss = () => Math.sqrt(-2 * Math.log(rnd() + 1e-12)) * Math.cos(2 * Math.PI * rnd());
  const P = space.platform();
  P.reset();
  const nodes = [{ pose: P.last(), crankDeg: P.lastQ().map((q) => q[0] / DEG), parent: -1 }], states = [P.save()];
  const objectives = [];
  for (const sign of [-1, 1]) {
    for (let k = 0; k < 6; k++) objectives.push((x) => sign * x.pose[k], (x) => sign * x.crankDeg[k]);
  }
  const best = objectives.map(() => 0);
  for (let i = 0; i < n; i++) {
    const from = Math.floor(rnd() * nodes.length), scale = [0.3, 1, 3][Math.floor(rnd() * 3)];
    P.restore(states[from]);
    const to = P.last().map((x, k) => x + gauss() * SPREAD[k] * scale * (rnd() < 0.5 ? 1 : 0.3));
    const r = space.segment(P, to, { step });
    if (!(r.u > 0)) continue;
    nodes.push({ pose: r.pose, crankDeg: P.lastQ().map((q) => q[0] / DEG), parent: from });
    states.push(P.save());
    objectives.forEach((value, o) => { if (value(nodes.at(-1)) > value(nodes[best[o]])) best[o] = nodes.length - 1; });
  }
  return { nodes, best: [...new Set(best)] };
}

export function pathTo(nodes, k) {
  const out = [];
  for (; k >= 0; k = nodes[k].parent) out.unshift(nodes[k].pose);
  return out;
}
