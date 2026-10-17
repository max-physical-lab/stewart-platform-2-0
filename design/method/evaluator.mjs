// Design evaluations at a fidelity level, through the pool and the cache.
//   coverage(design, L, {stopOnFault})  every ray of level L from home (walk
//       or root method; on the deciding pairs only after setPairs(L, pairs)). stopOnFault: return as soon as one ray ends at a
//       plate-caused stop (the design is invalid; the remaining queued rays
//       are dropped). Rays run in order of how often they found such a stop
//       before, so invalid probes end early.
//       A root ray another level of the same samples (method, verify, all
//       parts) already has unrefined (rays.mjs `refined`) is that ray at
//       every refine: it is reused, not run again.
//   rayCount()          rays run and reused so far, per level
//   rays(design, L, idx)  level L's rays idx only (cached, reused or run;
//       null if infeasible); peek(design, L): the cached or reusable ones
//       only (nothing run, home not checked: the rest are null)
//   score(design, L)   coverage + stiffness over the reach poses
//   stiffEach(design, poses)  stiffness at each pose (fullmodel stiffnessEach;
//       null if infeasible)
//   rate(x, base)      J = min(Kt, Kr) and Q = J·(s_min/s_min,base)² against
//       the baseline at the same level (select.mjs definitions)
//   full(design, L)    full model over the reach poses (reporting)
//   ik(design, L)      each of level L's rays' IK-only stop {s, stop}: for root
//       rays an upper bound of that ray's s within rays.mjs TOL (ikRoot; ms per ray)
//   workers            the pool's size
//   worst(design, L)   adaptive least-reach direction seeded by L's worst rays
//       (sphere.mjs), walked with the meshes: how far below the fixed rays'
//       s_min the continuous minimum lies
// A stretched design (ops.mjs shapeOf) first gets its re-swept joint limits
// (once per leg shape, a pool task per leg, cached); its tasks carry that table.
// Every task gets the design its key names (keyDesign): the results cached
// under a key are of one geometry, whichever design asked first.
import { createHash } from 'node:crypto';
import { directions } from '../evaluate.mjs';
import { reachPoses } from '../fullmodel.mjs';
import { keyValue, PARAMS, shapeOf } from './ops.mjs';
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

// The design its key (spec.mjs designKey, ops.mjs keyValue) names: a
// parameter whose key is the built twin's takes the built value, any other its
// 6 decimals. A function of the key alone, so the designs sharing a key are
// one geometry. Here, not in spec.mjs (keys only): it shapes the cached values.
export const keyDesign = (d, built) => Object.fromEntries(Object.entries(d).map(([k, v]) => {
  if (!PARAMS.includes(k)) return [k, v];
  if (!Number.isFinite(v)) throw new Error(`design ${k}: ${v}`);
  const x = keyValue(v);
  return [k, built?.[k] !== undefined && keyValue(built[k]) === x ? built[k] : +x];
}));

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
    design = keyDesign(design, built);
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
    const t = { ...task, design: keyDesign(task.design, built) }, table = await limits(t.design);
    return pool.run(table ? { ...t, limits: table } : t, opts);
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

  const count = { run: {}, reused: {} }; // rays run and reused per level
  // Level L's ray i of design dk if known: cached at L, or an unrefined root
  // ray of another level with the same samples (then stored under L too).
  function known(dk, L, i) {
    const lv = levels[L], dir = lv.dirs[i], own = cache.get(rayKey(dk, L, dir));
    if (own || lv.method !== 'root' || lv.pairs) return own;
    for (const [M, mv] of Object.entries(levels)) {
      if (M === L || mv.method !== 'root' || mv.pairs || mv.verify !== lv.verify) continue;
      const r = cache.get(rayKey(dk, M, dir));
      if (r?.refined === false) { cache.set(rayKey(dk, L, dir), r); count.reused[L] = (count.reused[L] ?? 0) + 1; return r; }
    }
    return undefined;
  }

  // Run rays idx of level L (into[i] filled in place); stopOnFault cancels the
  // rest at the first plate-caused stop. -> whether one was found.
  async function runRays(design, L, idx, into, stopOnFault) {
    const dk = designKey(design), lv = levels[L];
    const g = `${dk}|${L}|${group++}`, size = Math.min(8, Math.max(1, Math.ceil(idx.length / (2 * pool.size))));
    const chunks = [];
    let found = false;
    for (let i = 0; i < idx.length; i += size) chunks.push(idx.slice(i, i + size));
    await Promise.all(chunks.map(async (part) => {
      const res = await run({ kind: 'rays', design, dirs: part.map((i) => lv.dirs[i]), refine: lv.refine, half, clear,
        method: lv.method, verify: lv.verify, pairs: lv.pairs ?? null }, { group: g });
      if (!res) return; // cancelled
      count.run[L] = (count.run[L] ?? 0) + res.rays.length;
      res.rays.forEach((ray, j) => {
        into[part[j]] = ray;
        cache.set(rayKey(dk, L, ray.dir), ray);
        if (DESIGN.has(ray.stop?.cls)) {
          const k = r9(ray.dir).join();
          faults.set(k, (faults.get(k) ?? 0) + 1);
          found = true;
          if (stopOnFault) pool.cancel(g);
        }
      });
    }));
    return found;
  }

  // Level L's known rays (sparse array over L's directions), nothing run.
  async function peek(design, L) {
    const dk = designKey(design);
    return levels[L].dirs.map((_, i) => known(dk, L, i) ?? null);
  }

  // Level L's rays idx (sparse array over L's directions); null if infeasible.
  async function rays(design, L, idx) {
    const h = await home(design), dk = designKey(design), lv = levels[L];
    if (h.infeasible) return null;
    const out = new Array(lv.dirs.length).fill(null), todo = [];
    for (const i of idx) {
      const c = h.home.violation ? { dir: lv.dirs[i], s: 0, stop: h.home.violation, stab: [], refined: false } : known(dk, L, i);
      if (c) out[i] = c; else todo.push(i);
    }
    if (todo.length) await runRays(design, L, todo, out, false);
    return out;
  }

  async function coverage(design, L, { stopOnFault = false } = {}) {
    const t0 = performance.now(), dk = designKey(design), lv = levels[L];
    const h = await home(design);
    if (h.infeasible) return { design, infeasible: h.infeasible };
    const n = lv.dirs.length, rays = new Array(n).fill(null);
    let found = false, todo = [];
    const order = [...lv.dirs.keys()].sort((a, b) => seen(lv.dirs[b]) - seen(lv.dirs[a]) || a - b);
    for (const i of order) {
      const c = h.home.violation ? { dir: lv.dirs[i], s: 0, stop: h.home.violation, stab: [], refined: false } : known(dk, L, i);
      if (c) { rays[i] = c; found ||= DESIGN.has(c.stop?.cls); } else todo.push(i);
    }
    const cached = n - todo.length; // known: cached or reused
    if (found && stopOnFault) todo = [];
    if (todo.length) found = (await runRays(design, L, todo, rays, stopOnFault)) || found;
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

  // Stiffness at each pose, keyed by a hash of the poses.
  async function stiffEach(design, poses) {
    const key = ['stiffEach', designKey(design), hash(poses)];
    let v = cache.get(key);
    if (v === undefined) {
      v = (await run({ kind: 'stiffness', design, poses, each: true })).stiffness ?? null;
      cache.set(key, v);
    }
    return v;
  }

  async function ik(design, L) {
    const dk = designKey(design), dirs = levels[L].dirs, key = (dir) => ['ik', dk, r9(dir), half];
    const todo = dirs.filter((dir) => cache.get(key(dir)) === undefined);
    const size = Math.max(1, Math.ceil(todo.length / (2 * pool.size)));
    await Promise.all(Array.from({ length: Math.ceil(todo.length / size) }, async (_, c) => {
      const part = todo.slice(c * size, (c + 1) * size), res = await run({ kind: 'ik', design, dirs: part, half });
      part.forEach((dir, j) => cache.set(key(dir), res.infeasible ? { s: 0, stop: null } : { s: res.rays[j].s, stop: res.rays[j].stop }));
    }));
    return dirs.map((dir) => cache.get(key(dir)));
  }

  async function worst(design, L, { seeds = 3 } = {}) {
    const cov = await coverage(design, L), lv = levels[L];
    const worstRays = [...cov.rays].sort((a, b) => a.s - b.s).slice(0, seeds);
    const mesh = worstRays.some((r) => r.stop?.type === 'collision' || r.stop?.type === 'clearance');
    const res = await run({ kind: 'worst', design, seeds: worstRays.map((r) => r.dir), half, clear,
      refine: lv.refine, verify: lv.verify ?? 0.25, mesh });
    return { ...res.worst, searched: mesh ? 'mesh' : 'ik', sMin: cov.sMin };
  }

  return { levels, workers: pool.size, rayCount: () => structuredClone(count), home, coverage, rays, peek, score, stiffEach, full, rate, ik, worst, limits, setPairs };
}
