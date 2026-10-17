// Design evaluations at a fidelity level, through the pool and the cache.
//   coverage(design, L, {stopOnFault})  every ray of level L walked from home
//       (evaluate.mjs semantics). stopOnFault: return as soon as one ray
//       ends at a plate-caused stop (the design is invalid; the remaining
//       queued rays are dropped). Rays run in order of how often they found
//       such a stop before, so invalid probes end early.
//   score(design, L)   coverage + stiffness over the reach poses: J, Q
//       against the baseline at the same level (select.mjs definitions)
//   full(design, L)    full model over the reach poses (reporting)
import { directions } from '../evaluate.mjs';
import { reachPoses } from '../fullmodel.mjs';
import { designKey } from './spec.mjs';

const r9 = (v) => v.map((x) => +x.toFixed(9));
const DESIGN = new Set(['design']);

// evaluate.mjs's summary of a ray set (rays may be partial: valid is then false).
export function summarize(home, rays) {
  const stab = [home, ...rays.flatMap((r) => r.stab)];
  const faults = rays.filter((r) => DESIGN.has(r.stop?.cls)).length;
  return {
    valid: !home.violation && faults === 0, faults,
    sMin: Math.min(...rays.map((r) => r.s)), sMean: rays.reduce((a, r) => a + r.s, 0) / rays.length,
    sigmaMinWorst: Math.min(...stab.map((x) => x.sigmaMin)), kappaWorst: Math.max(...stab.map((x) => x.kappa)),
  };
}

export function makeEvaluator({ pool, cache, spec, log = () => {} }) {
  const { half, clear } = spec.task;
  const levels = Object.fromEntries(Object.entries(spec.fidelity).map(([L, f]) => {
    const dirs = directions(f.dirs, f.seed);
    return [L, { ...f, dirs, faults: dirs.map(() => 0) }];
  }));
  let group = 0;
  const homeKey = (dk) => ['home', dk, clear];
  const rayKey = (dk, L, dir) => ['ray', dk, r9(dir), levels[L].refine, half, clear];

  async function home(design) {
    const dk = designKey(design), key = homeKey(dk);
    let h = cache.get(key);
    if (!h) {
      h = await pool.run({ kind: 'home', design, clear });
      h = h.infeasible ? { infeasible: h.infeasible } : { home: h.home, plateRadius: h.plateRadius };
      cache.set(key, h);
    }
    return h;
  }

  async function coverage(design, L, { stopOnFault = false, queue = 'now' } = {}) {
    const t0 = performance.now(), dk = designKey(design), lv = levels[L];
    const h = await home(design);
    if (h.infeasible) return { design, infeasible: h.infeasible };
    const n = lv.dirs.length, rays = new Array(n).fill(null);
    let found = false, todo = [];
    const order = [...lv.dirs.keys()].sort((a, b) => lv.faults[b] - lv.faults[a] || a - b);
    for (const i of order) {
      const c = h.home.violation ? { dir: lv.dirs[i], s: 0, stop: h.home.violation, stab: [] } : cache.get(rayKey(dk, L, lv.dirs[i]));
      if (c) { rays[i] = c; found ||= DESIGN.has(c.stop?.cls); } else todo.push(i);
    }
    const cached = n - todo.length;
    if (found && stopOnFault) todo = [];
    if (todo.length) {
      const g = `${dk}|${L}|${group++}`, size = Math.min(8, Math.max(1, Math.ceil(todo.length / (2 * pool.size))));
      const chunks = [];
      for (let i = 0; i < todo.length; i += size) chunks.push(todo.slice(i, i + size));
      await Promise.all(chunks.map(async (idx) => {
        const res = await pool.run({ kind: 'rays', design, dirs: idx.map((i) => lv.dirs[i]), refine: lv.refine, half, clear },
          { group: g, queue });
        if (!res) return; // cancelled
        res.rays.forEach((ray, j) => {
          rays[idx[j]] = ray;
          cache.set(rayKey(dk, L, ray.dir), ray);
          if (DESIGN.has(ray.stop?.cls)) {
            lv.faults[idx[j]]++;
            found = true;
            if (stopOnFault) pool.cancel(g);
          }
        });
      }));
    }
    const done = rays.filter(Boolean), complete = done.length === n;
    const out = { design, level: L, complete, plateRadius: h.plateRadius, home: h.home,
      ...summarize(h.home, done), rays: complete ? rays : done, refine: lv.refine };
    if (!complete) out.valid = false;
    log({ ev: 'coverage', level: L, design, valid: out.valid, sMin: out.sMin, faults: out.faults, complete,
      cached, rays: done.length - cached, ms: Math.round(performance.now() - t0) });
    return out;
  }

  async function cached(kind, design, poses) {
    const key = [kind, designKey(design), poses];
    let v = cache.get(key);
    if (v === undefined) {
      const res = await pool.run({ kind, design, poses });
      v = res[kind];
      cache.set(key, v);
    }
    return v;
  }

  // Coverage + stiffness of a design; J and Q need the baseline's score at L.
  async function score(design, L, opts) {
    const cov = await coverage(design, L, opts);
    if (cov.infeasible || !cov.complete) return cov;
    const t0 = performance.now();
    const stiff = await cached('stiffness', design, reachPoses(cov.rays));
    log({ ev: 'stiffness', level: L, design, ms: Math.round(performance.now() - t0) });
    return { ...cov, stiff };
  }

  const full = async (design, L) => {
    const cov = await coverage(design, L);
    return cached('full', design, reachPoses(cov.rays));
  };

  // J = min(Kt, Kr) and Q = J·(s_min/s_min,base)², both against base (same level).
  const rate = (x, base) => {
    const J = Math.min(x.stiff.stiffT / base.stiff.stiffT, x.stiff.stiffR / base.stiff.stiffR);
    return { J, Q: J * (x.sMin / base.sMin) ** 2 };
  };

  return { levels, home, coverage, score, full, rate };
}
