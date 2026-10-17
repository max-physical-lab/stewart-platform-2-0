// Design evaluations at a fidelity level, through the pool and the cache.
//   coverage(design, L, {stopOnFault})  every ray of level L from home (walk
//       or root method; on the deciding pairs only after setPairs(L, pairs)). stopOnFault: return as soon as one ray ends at a
//       plate-caused stop (the design is invalid; the remaining queued rays
//       are dropped). Rays run in order of how often they found such a stop
//       before, so invalid probes end early.
//   score(design, L)   coverage + stiffness over the reach poses
//   rate(x, base)      J = min(Kt, Kr) and Q = J·(s_min/s_min,base)² against
//       the baseline at the same level (select.mjs definitions)
//   full(design, L)    full model over the reach poses (reporting)
//   ikMin(design, L)   smallest IK-only stop over level L's rays: an upper
//       bound of s_min at L (rays.mjs ikRoot; ms per ray)
//   worst(design, L)   adaptive least-reach direction seeded by L's worst rays
//       (sphere.mjs), walked with the meshes: how far below the fixed rays'
//       s_min the continuous minimum lies
// A stretched design (ops.mjs shapeOf) first gets its re-swept joint limits
// (once per leg shape, a pool task per leg, cached); its tasks carry that table.
import { createHash } from 'node:crypto';
import { directions } from '../evaluate.mjs';
import { reachPoses } from '../fullmodel.mjs';
import { shapeOf } from './ops.mjs';
import { designKey } from './spec.mjs';

const r9 = (v) => v.map((x) => +x.toFixed(9));
const hash = (x) => createHash('sha1').update(JSON.stringify(x)).digest('hex');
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

// built: the built twin's parameters (ops.mjs builtParams), legs: its leg count.
export function makeEvaluator({ pool, cache, spec, built, legs, log = () => {} }) {
  const { half, clear } = spec.task;
  const levels = Object.fromEntries(Object.entries(spec.fidelity).map(([L, f]) => [L, { ...f, dirs: directions(f.dirs, f.seed) }]));
  const faults = new Map(); // direction -> plate-caused stops seen (any level): ray order
  const seen = (dir) => faults.get(r9(dir).join()) ?? 0;
  let group = 0;
  const rayKey = (dk, L, dir) => ['ray', dk, r9(dir), levels[L].refine, half, clear, levels[L].method, levels[L].verify ?? null,
    levels[L].pairs ? hash(levels[L].pairs) : null];
  // A level's rays checked on the deciding part pairs only (funnel proxy):
  // [a, b, kind] with a, b part names without their legs/leg_i/ prefix.
  function setPairs(L, pairs) {
    levels[L].pairs = [...new Map(pairs.map((p) => [p.join('|'), p])).values()].sort((x, y) => x.join('|').localeCompare(y.join('|')));
  }

  const sweeps = new Map(); // leg shape -> Promise of its joint-limit table
  function limits(design) {
    const sh = built && shapeOf(design, built);
    if (!sh) return null;
    const key = ['limits', sh.key, design.e ?? built.e];
    if (!sweeps.has(key.join())) {
      sweeps.set(key.join(), (async () => {
        let t = cache.get(key);
        if (!t) {
          const t0 = performance.now();
          const rows = await Promise.all(Array.from({ length: legs }, (_, leg) => pool.run({ kind: 'limits', design, leg })));
          t = rows.map((x) => x.row);
          cache.set(key, t);
          log({ ev: 'limits', shape: sh.key, joints: rows[0].joints, ms: Math.round(performance.now() - t0) });
        }
        return t;
      })().catch((e) => { sweeps.delete(key.join()); throw e; }));
    }
    return sweeps.get(key.join());
  }
  const run = async (task, opts) => {
    const table = await limits(task.design);
    return pool.run(table ? { ...task, limits: table } : task, opts);
  };

  async function home(design) {
    const key = ['home', designKey(design), clear];
    let h = cache.get(key);
    if (!h) {
      h = await run({ kind: 'home', design, clear });
      h = h.infeasible ? { infeasible: h.infeasible } : { home: h.home, plateRadius: h.plateRadius };
      cache.set(key, h);
    }
    return h;
  }

  async function coverage(design, L, { stopOnFault = false } = {}) {
    const t0 = performance.now(), dk = designKey(design), lv = levels[L];
    const h = await home(design);
    if (h.infeasible) return { design, infeasible: h.infeasible };
    const n = lv.dirs.length, rays = new Array(n).fill(null);
    let found = false, todo = [];
    const order = [...lv.dirs.keys()].sort((a, b) => seen(lv.dirs[b]) - seen(lv.dirs[a]) || a - b);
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
        const res = await run({ kind: 'rays', design, dirs: idx.map((i) => lv.dirs[i]), refine: lv.refine, half, clear,
          method: lv.method, verify: lv.verify, pairs: lv.pairs ?? null }, { group: g });
        if (!res) return; // cancelled
        res.rays.forEach((ray, j) => {
          rays[idx[j]] = ray;
          cache.set(rayKey(dk, L, ray.dir), ray);
          if (DESIGN.has(ray.stop?.cls)) {
            const k = r9(ray.dir).join();
            faults.set(k, (faults.get(k) ?? 0) + 1);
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

  // Pose-set results (stiffness, full model), keyed by a hash of the poses.
  async function posed(kind, design, poses) {
    const key = [kind, designKey(design), hash(poses)];
    let v = cache.get(key);
    if (v === undefined) {
      v = (await run({ kind, design, poses }))[kind];
      cache.set(key, v);
    }
    return v;
  }

  async function score(design, L, opts) {
    const cov = await coverage(design, L, opts);
    if (cov.infeasible || !cov.complete) return cov;
    const t0 = performance.now();
    const stiff = await posed('stiffness', design, reachPoses(cov.rays, half));
    log({ ev: 'stiffness', level: L, design, ms: Math.round(performance.now() - t0) });
    return { ...cov, stiff };
  }

  const rate = (x, base) => {
    const J = Math.min(x.stiff.stiffT / base.stiff.stiffT, x.stiff.stiffR / base.stiff.stiffR);
    return { J, Q: J * (x.sMin / base.sMin) ** 2 };
  };

  const full = async (design, L) => {
    const cov = await coverage(design, L);
    return cov.infeasible ? null : posed('full', design, reachPoses(cov.rays, half));
  };

  async function ikMin(design, L) {
    const dk = designKey(design), dirs = levels[L].dirs, key = (dir) => ['ik', dk, r9(dir), half];
    const todo = dirs.filter((dir) => cache.get(key(dir)) === undefined);
    const size = Math.max(1, Math.ceil(todo.length / (2 * pool.size)));
    await Promise.all(Array.from({ length: Math.ceil(todo.length / size) }, async (_, c) => {
      const part = todo.slice(c * size, (c + 1) * size), res = await run({ kind: 'ik', design, dirs: part, half });
      part.forEach((dir, j) => cache.set(key(dir), res.infeasible ? { s: 0, stop: null } : { s: res.rays[j].s, stop: res.rays[j].stop }));
    }));
    return Math.min(...dirs.map((dir) => cache.get(key(dir)).s));
  }

  async function worst(design, L, { seeds = 3 } = {}) {
    const cov = await coverage(design, L), lv = levels[L];
    const worstRays = [...cov.rays].sort((a, b) => a.s - b.s).slice(0, seeds);
    const mesh = worstRays.some((r) => r.stop?.type === 'collision' || r.stop?.type === 'clearance');
    const res = await run({ kind: 'worst', design, seeds: worstRays.map((r) => r.dir), half, clear,
      refine: lv.refine, verify: lv.verify ?? 0.25, mesh });
    return { ...res.worst, searched: mesh ? 'mesh' : 'ik', sMin: cov.sMin };
  }

  return { levels, home, coverage, score, full, rate, ikMin, worst, limits, setPairs };
}
