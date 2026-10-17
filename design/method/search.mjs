// Search over a study's lattices with as few design evaluations as possible.
//
// Boundary tracking: per point x of the free variables, the boundary variable
// b is set to its smallest valid lattice value b*(x). Validity is taken as
// monotone in b, so a bracket (largest known invalid lo, smallest known
// valid hi) shrinks to hi - lo = 1. The first probes are a predicted pair
// (g, g-1), g from the thresholds already found at neighboring x (linear in
// x) or, with none, from the home pose alone (one collision check per probe:
// home-invalid is invalid); then galloping (doubling steps) away from the
// known side while the other is open, then bisection.
// Invalid probes end at their first plate-caused stop (evaluator stopOnFault).
//
// Free variable (one): Fibonacci/golden-section search for the highest
// screen-level Q of the boundary designs b*(x), on the lattice (Q along the
// boundary is taken as unimodal), or every lattice point (grid).
// One free variable for now (spec.mjs refuses more).
import { lattice } from './spec.mjs';

export function makeSearch({ ev, spec, log = () => {} }) {
  const [bName, bVar] = Object.entries(spec.design.boundary)[0];
  const bVals = lattice(bVar), K = bVals.length;
  const [fName, fVar] = Object.entries(spec.design.free)[0];
  const fVals = lattice(fVar);
  const at = (i, k) => ({ ...spec.design.fixed, [fName]: fVals[i], [bName]: bVals[k] });
  const brackets = new Map(); // `${L}|${i}` -> {lo, hi}
  const found = { screen: new Map(), certify: new Map() }; // i -> b* index (null: none valid)
  const memo = new Map(); // `${L}|${i}` -> Promise of the boundary result

  async function homeValid(i, k) {
    const h = await ev.home(at(i, k));
    return !h.infeasible && !h.home.violation;
  }

  // Lower bracket from the home pose: largest home-invalid index below the
  // home threshold (bisection; -1 if b's lowest value is home-valid).
  async function homeFloor(i) {
    let lo = -1, hi = K;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (await homeValid(i, mid)) hi = mid; else lo = mid;
    }
    return lo;
  }

  // Predicted b* index at free index i from thresholds found at level L.
  function predict(i, L) {
    const known = [...found[L]].filter(([, k]) => k !== null).sort((a, b) => a[0] - b[0]);
    if (L === 'certify' && found.screen.get(i) != null) return found.screen.get(i);
    if (!known.length) return null;
    const left = known.filter(([j]) => j < i), right = known.filter(([j]) => j > i);
    const two = left.length && right.length ? [left.at(-1), right[0]]
      : left.length >= 2 ? left.slice(-2) : right.length >= 2 ? right.slice(0, 2) : [known[0], known[0]];
    const [[i0, k0], [i1, k1]] = two;
    return Math.round(i0 === i1 ? k0 : k0 + ((k1 - k0) * (i - i0)) / (i1 - i0));
  }

  async function valid(i, k, L) {
    const c = await ev.coverage(at(i, k), L, { stopOnFault: true });
    return !c.infeasible && c.valid;
  }

  // Smallest valid b index at free index i, level L (null: none up to b's hi).
  function boundary(i, L) {
    const key = `${L}|${i}`;
    if (!memo.has(key)) memo.set(key, (async () => {
      const t0 = performance.now();
      const br = { lo: -1, hi: K };
      brackets.set(key, br);
      let guess = predict(i, L), up = 1, down = 1, probes = 0;
      if (guess === null) br.lo = await homeFloor(i);
      while (br.hi - br.lo > 1) {
        let ks;
        if (guess !== null && guess > br.lo && guess < br.hi) ks = guess - 1 > br.lo ? [guess, guess - 1] : [guess];
        else if (br.hi === K) { ks = [Math.min(br.lo + up, K - 1)]; up *= 2; }
        else if (br.lo === -1) { ks = [Math.max(br.hi - down, 0)]; down *= 2; }
        else ks = [(br.lo + br.hi) >> 1];
        guess = null;
        const ok = await Promise.all(ks.map((k) => valid(i, k, L)));
        probes += ks.length;
        ks.forEach((k, n) => {
          if (ok[n]) br.hi = Math.min(br.hi, k); else br.lo = Math.max(br.lo, k);
        });
        if (br.lo >= br.hi) {
          log({ ev: 'nonmonotone', level: L, [fName]: fVals[i], valid: br.hi, invalid: br.lo });
          br.lo = br.hi - 1; // the smallest valid probe stands; a lower valid one may exist
        }
      }
      const k = br.hi === K ? null : br.hi;
      found[L].set(i, k);
      log({ ev: 'boundary', level: L, [fName]: fVals[i], [bName]: k === null ? null : bVals[k], probes,
        ms: Math.round(performance.now() - t0) });
      return k;
    })());
    return memo.get(key);
  }

  // Boundary design at free index i, scored at level L (null: no valid b).
  const scored = new Map();
  function point(i, L) {
    const key = `${L}|${i}`;
    if (!scored.has(key)) scored.set(key, (async () => {
      const k = await boundary(i, L);
      if (k === null) return null;
      const res = await ev.score(at(i, k), L);
      return { i, k, design: at(i, k), res };
    })());
    return scored.get(key);
  }

  // Highest-Q free index at the screen level: golden section on the lattice
  // (or every point, in order so each boundary search starts from its
  // neighbor's). Q(i) needs the baseline: rate(i) -> number. A point with no
  // valid boundary design has Q = -Inf; the valid points are taken to form an
  // interval, so a golden step with both probes -Inf first finds a valid
  // point (coarse to fine) to know which side to keep.
  async function maximize(rate) {
    const f = async (i) => { const p = await point(i, 'screen'); return p ? rate(p) : -Infinity; };
    if (spec.search.strategy === 'grid') {
      for (let i = 0; i < fVals.length; i++) await f(i);
      return;
    }
    async function feasible(a, b, tried) {
      const done = new Set(tried);
      for (let h = Math.max(1, (b - a) >> 2); ; h >>= 1) {
        const xs = [];
        for (let x = a; x <= b; x += h) if (!done.has(x)) { xs.push(x); done.add(x); }
        const v = await Promise.all(xs.map(f)), hit = xs.find((_, n) => v[n] > -Infinity);
        if (hit !== undefined) return hit;
        if (h === 1) return null;
      }
    }
    let a = 0, b = fVals.length - 1;
    const G = (Math.sqrt(5) - 1) / 2;
    while (b - a > 3) {
      let c = b - Math.round(G * (b - a)), d = a + Math.round(G * (b - a));
      if (c >= d) { c = a + Math.floor((b - a) / 2); d = c + 1; }
      const [fc, fd] = await Promise.all([f(c), f(d)]);
      if (fc === -Infinity && fd === -Infinity) {
        const x = await feasible(a, b, [c, d]);
        if (x === null) return; // no valid design at all
        if (x < c) b = c - 1; else if (x < d) { a = c + 1; b = d - 1; } else a = d + 1;
      } else if (fc >= fd) b = d - 1; else a = c + 1;
    }
    await Promise.all(Array.from({ length: b - a + 1 }, (_, n) => f(a + n)));
  }

  return { fName, bName, fVals, bVals, at, point, boundary, maximize, found, scored };
}
