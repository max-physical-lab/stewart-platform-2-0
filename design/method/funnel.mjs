// Multi-variable search (search.strategy "funnel"): proxy -> screen -> certify.
//
// 0 Calibrate. Mesh screen boundary searches at the start point (the lattice
//   point nearest the baseline) and, with calibrate "axes", at each free
//   variable's two ends (others at the start); then every ray of each
//   boundary design and of the invalid design just below it. Every
//   plate-caused or range stop the meshes report names a part pair: those
//   pairs are the deciding features, and the proxy level checks only them
//   (the home check stays full). IK-side stops (reach, branch, joint ranges) are exact at every
//   level. Every later mesh screen does the same (its boundary design and
//   the invalid one below it, every ray) and reports the pairs the proxy
//   lacked (misses).
// 1 Proxy search: compass search on the free lattice (each variable polled
//   ± h, h from a quarter of its range halving to 1), at every point the
//   boundary design b*(x) by boundary tracking (boundary.mjs; predicted from
//   the nearest point already tracked), Q at the proxy level.
// 2 Screen: the proxy's best points (Q within `margin` of the best, at most
//   `top`) on the meshes (b* predicted by the proxy's), then mesh compass
//   polls at h = 1 from the best until no neighbor is better: a screen-level
//   local optimum.
// 3 Certify: best-first over the screened points by the upper bound of
//   decide.mjs (screen stiffness, s_up = min(s_min,S + Δs, IK-only certify
//   stop)); the certified ties within `tie` go to the higher J. Then the ±1
//   neighbors of the pick and of the best certified point are screened (and
//   certified while their bound reaches the tie band), until neither
//   changes: the screen and certify rankings differ (fewer rays), so the
//   screen optimum's neighborhood is not the certified one's.
// Not proven: global optimality over the lattice (the searches are local);
// the result says where the pick sits on a variable's bound (`atBound`:
// widen it and rerun) and whether stage 2 ended at a screen-level local
// optimum (`local`). The certify time includes stage 3's neighbor screens.
import { homeFloor, track } from './boundary.mjs';
import { pairOf } from './pairs.mjs';
import { STEP } from './rays.mjs';
import { lattice } from './spec.mjs';

export function makeFunnel({ ev, spec, log = () => {} }) {
  const [bName, bVar] = Object.entries(spec.design.boundary)[0], bVals = lattice(bVar), K = bVals.length;
  const free = Object.entries(spec.design.free).map(([name, v]) => ({ name, vals: lattice(v) }));
  const { top, margin, calibrate } = spec.search, { tie } = spec.decision;
  const id = (x) => x.join(',');
  const named = (x) => Object.fromEntries(free.map((f, j) => [f.name, f.vals[x[j]]]));
  const at = (x, k) => ({ ...spec.design.fixed, ...named(x), [bName]: bVals[k] });
  const found = { proxy: new Map(), screen: new Map(), certify: new Map() }; // id -> {x, k}
  const memo = new Map(), scored = new Map(), pairs = new Map(), misses = new Map(), homeOnly = new Map();

  function nearest(x, L) {
    let best = null;
    for (const p of found[L].values()) {
      if (p.k === null) continue;
      const d = p.x.reduce((s, v, j) => s + Math.abs(v - x[j]), 0);
      if (!best || d < best.d) best = { d, k: p.k };
    }
    return best?.k ?? null;
  }
  const predict = (x, L) => (L === 'certify' ? found.screen.get(id(x))?.k ?? null
    : L === 'screen' ? found.proxy.get(id(x))?.k ?? nearest(x, 'screen') : nearest(x, 'proxy')) ?? null;

  // every mesh-screen ray stop: a deciding pair (calibration) or a proxy miss.
  // Complete coverages only: which rays a cancelled (stopOnFault) one ran
  // depends on timing and on the cache, so the pairs would too. A home
  // violation (every ray carries it) still calibrates — the pair is in reach
  // near the boundary — but is no miss: the proxy's home check is the full
  // one. Later, such a pair the proxy lacks is listed apart (homeOnly).
  const note = (c, L) => {
    if (L !== 'screen' || !c.complete) return;
    const home = Boolean(c.home?.violation), known = ev.levels.proxy.pairs;
    for (const r of c.rays) {
      const p = pairOf(r.stop), k = p?.join('|');
      if (!p) continue;
      if (!known) pairs.set(k, p);
      else if (!known.some((q) => q.join('|') === k)) (home ? homeOnly : misses).set(k, p);
    }
  };

  function boundary(x, L) {
    const key = `${L}|${id(x)}`;
    if (!memo.has(key)) memo.set(key, (async () => {
      const t0 = performance.now();
      const homeValid = async (k) => { const h = await ev.home(at(x, k)); return !h.infeasible && !h.home.violation; };
      const { k, probes } = await track({
        K, guess: predict(x, L), floor: () => homeFloor(K, homeValid),
        valid: async (k) => { const c = await ev.coverage(at(x, k), L, { stopOnFault: true }); return !c.infeasible && c.valid; },
        nonmonotone: (v, inv) => log({ ev: 'nonmonotone', level: L, ...named(x), valid: v, invalid: inv }),
      });
      found[L].set(id(x), { x, k });
      log({ ev: 'boundary', level: L, ...named(x), [bName]: k === null ? null : bVals[k], probes, ms: Math.round(performance.now() - t0) });
      return k;
    })());
    return memo.get(key);
  }

  function point(x, L) {
    const key = `${L}|${id(x)}`;
    if (!scored.has(key)) scored.set(key, (async () => {
      const k = await boundary(x, L);
      if (k === null) return null;
      // at the screen level also the design just below: what makes this the boundary
      const [res, below] = await Promise.all([ev.score(at(x, k), L), L === 'screen' && k > 0 ? ev.coverage(at(x, k - 1), L) : null]);
      note(res, L);
      if (below) note(below, L);
      const p = { x, k, design: at(x, k), res };
      log({ ev: 'scored', level: L, ...named(x), [bName]: bVals[k], Q: rate(p, L).Q });
      return p;
    })());
    return scored.get(key);
  }

  const base = {};
  const rate = (p, L) => ev.rate(p.res, base[L]);
  const Q = async (x, L) => { const p = await point(x, L); return p ? rate(p, L).Q : -Infinity; };
  const polls = (x, h) => free.flatMap((f, j) => [1, -1].map((s) => {
    const y = [...x];
    y[j] = Math.min(f.vals.length - 1, Math.max(0, x[j] + s * h[j]));
    return y;
  })).filter((y) => id(y) !== id(x));

  async function run(baseline) {
    const t0 = performance.now(), ms = {};
    const start = free.map((f) => f.vals.reduce((b, v, i) => (Math.abs(v - baseline[f.name]) < Math.abs(f.vals[b] - baseline[f.name]) ? i : b), 0));

    // 0 calibration on the meshes
    base.screen = await ev.score(baseline, 'screen');
    note(base.screen, 'screen');
    const calib = [start, ...(calibrate === 'axes' ? free.flatMap((f, j) => [0, f.vals.length - 1].map((i) => start.map((v, n) => (n === j ? i : v)))) : [])];
    // each calibration point's boundary design and the invalid one just below
    // it, every ray (point): the range stops and the plate-caused faults that decide
    await Promise.all([...new Map(calib.map((x) => [id(x), x])).values()].map((x) => point(x, 'screen')));
    ev.setPairs('proxy', [...pairs.values()]);
    log({ ev: 'calibrated', pairs: ev.levels.proxy.pairs });
    ms.calibrate = performance.now() - t0;

    // 1 proxy compass search
    base.proxy = await ev.score(baseline, 'proxy');
    let x = start, fx = await Q(x, 'proxy'), h = free.map((f) => Math.max(1, Math.round((f.vals.length - 1) / 4)));
    for (;;) {
      const ys = polls(x, h), qs = await Promise.all(ys.map((y) => Q(y, 'proxy')));
      const b = qs.reduce((bi, q, n) => (q > fx + 1e-12 && (bi < 0 || q > qs[bi]) ? n : bi), -1);
      if (b >= 0) { x = ys[b]; fx = qs[b]; log({ ev: 'proxy-move', ...named(x), Q: fx, h }); continue; }
      if (h.every((v) => v === 1)) break;
      h = h.map((v) => Math.max(1, v >> 1));
    }
    ms.proxy = performance.now() - t0 - ms.calibrate;

    // 2 mesh screen: the proxy's best points, then compass polls at h = 1
    const prox = (await Promise.all([...scored.keys()].filter((k) => k.startsWith('proxy|')).map((k) => scored.get(k))))
      .filter(Boolean).map((p) => ({ p, Q: rate(p, 'proxy').Q })).sort((a, b) => b.Q - a.Q);
    const cand = prox.length ? prox.filter((c) => c.Q >= (1 - margin) * prox[0].Q).slice(0, top).map((c) => c.p.x) : [];
    await Promise.all(cand.map((y) => point(y, 'screen')));
    const screened = async () => (await Promise.all([...scored.keys()].filter((k) => k.startsWith('screen|')).map((k) => scored.get(k)))).filter(Boolean);
    const bestScreen = async () => (await screened()).reduce((a, p) => (!a || rate(p, 'screen').Q > rate(a, 'screen').Q ? p : a), null);
    let s = await bestScreen(), local = false;
    while (s) {
      const ys = polls(s.x, free.map(() => 1));
      await Promise.all(ys.map((y) => point(y, 'screen')));
      const n = await bestScreen();
      if (id(n.x) === id(s.x)) { local = true; break; }
      s = n;
    }
    ms.screen = performance.now() - t0 - ms.calibrate - ms.proxy;

    // 3 certify, best-first over the screened points
    base.certify = await ev.score(baseline, 'certify');
    const ds = STEP / 2 ** spec.fidelity.screen.refine, cert = new Map(), ub = new Map();
    const bound = async (p) => {
      const sIK = spec.fidelity.certify.method === 'root' ? await ev.ikMin(p.design, 'certify') : Infinity, b = base.certify, r = p.res;
      return Math.min(r.stiff.stiffT / b.stiff.stiffT, r.stiff.stiffR / b.stiff.stiffR) * (Math.min(r.sMin + ds, sIK) / b.sMin) ** 2;
    };
    let best = -Infinity, rows = [], Qmax = -Infinity, tied = [], pick = null;
    for (;;) {
      const S = await screened();
      await Promise.all(S.filter((p) => !ub.has(id(p.x))).map(async (p) => ub.set(id(p.x), await bound(p))));
      for (;;) {
        const open = S.filter((p) => !cert.has(id(p.x)) && ub.get(id(p.x)) >= (1 - tie) * best).sort((a, b) => ub.get(id(b.x)) - ub.get(id(a.x)));
        if (!open.length) break;
        await Promise.all(open.slice(0, 2).map(async (p) => {
          const c = await point(p.x, 'certify'), r = c && rate(c, 'certify');
          cert.set(id(p.x), c && { c, ...r, ub: ub.get(id(p.x)) });
          if (r) best = Math.max(best, r.Q);
          log({ ev: 'certified', ...named(p.x), ub: ub.get(id(p.x)), Q: r?.Q ?? null, J: r?.J ?? null });
        }));
      }
      rows = [...cert.values()].filter(Boolean);
      if (!rows.length) break;
      Qmax = Math.max(...rows.map((r) => r.Q));
      tied = rows.filter((r) => r.Q >= (1 - tie) * Qmax);
      pick = tied.reduce((a, r) => (!a || r.J > a.J ? r : a), null);
      const around = [pick, rows.find((r) => r.Q === Qmax)];
      const ys = [...new Map(around.flatMap((r) => polls(r.c.x, free.map(() => 1))).map((y) => [id(y), y])).values()]
        .filter((y) => !scored.has(`screen|${id(y)}`));
      if (!ys.length) break;
      log({ ev: 'certify-polls', around: around.map((r) => named(r.c.x)), n: ys.length });
      await Promise.all(ys.map((y) => point(y, 'screen')));
    }
    ms.certify = performance.now() - t0 - ms.calibrate - ms.proxy - ms.screen;
    const worst = await Promise.all(tied.map(async (r) => ({ design: r.c.design, ...(await ev.worst(r.c.design, 'certify')) })));
    ms.worst = performance.now() - t0 - ms.calibrate - ms.proxy - ms.screen - ms.certify;

    const row = (p, L) => ({ design: p.design, valid: p.res.valid, sMin: p.res.sMin, plateRadius: p.res.plateRadius,
      ...rate(p, L), Kt: p.res.stiff.stiffT, Kr: p.res.stiff.stiffR });
    const level = async (L) => (await Promise.all([...scored.keys()].filter((k) => k.startsWith(`${L}|`)).map((k) => scored.get(k))))
      .filter(Boolean).map((p) => row(p, L)).sort((a, b) => b.Q - a.Q);
    // proxy vs screen where both were tracked: the proxy's calibration error
    const agree = [...found.screen.values()].filter((p) => found.proxy.has(id(p.x))).map((p) => {
      const q = found.proxy.get(id(p.x));
      return { ...named(p.x), screen: p.k === null ? null : bVals[p.k], proxy: q.k === null ? null : bVals[q.k] };
    });
    return {
      pick: pick && row(pick.c, 'certify'), Qmax, tied: tied.map((r) => r.c.design), worst,
      local, atBound: pick ? free.filter((f, j) => pick.c.x[j] === 0 || pick.c.x[j] === f.vals.length - 1).map((f) => f.name) : [],
      calibration: { pairs: ev.levels.proxy.pairs, misses: [...misses.values()], homeOnly: [...homeOnly.values()], boundary: agree },
      proxy: await level('proxy'), screen: await level('screen'),
      certify: [...cert].map(([k, c]) => (c ? { ub: c.ub, ...row(c.c, 'certify') } : { ...named(k.split(',').map(Number)), none: true })),
      boundViolations: rows.filter((r) => r.Q > r.ub * (1 + 1e-9)).map((r) => ({ design: r.c.design, Q: r.Q, ub: r.ub })),
      base: Object.fromEntries(Object.entries(base).map(([L, b]) => [L, { design: b.design, sMin: b.sMin, stiffT: b.stiff.stiffT, stiffR: b.stiff.stiffR }])),
      ms: Object.fromEntries(Object.entries(ms).map(([k, v]) => [k, Math.round(v)])),
    };
  }

  return { run, free, bName, bVals };
}
