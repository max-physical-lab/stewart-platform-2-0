// The decision with a certificate. Screen: maximize Q over the free lattice
// (search.maximize). Certify: best-first over the bounds of certify.mjs — per
// screened point an upper bound of its certify Q that tightens with every
// certify ray run (home, the screen rays the certify level reproduces, the
// rays run, the IK-only stops), taken over the screen boundary design and the
// next β; a point leaves once its bound is below (1 - tie)·(best certified
// Q). An unscreened lattice point is bounded, Q being unimodal along the
// boundary, by its screened neighbors' bounds; it is screened once that
// reaches the band. So the certify-level tie set is complete under the
// premises of certify.mjs and that one; the pick is the highest J in it
// (design/method/spec.mjs). The pick and its ties then get the adaptive
// worst-direction search (evaluator.worst).
import { makeCertifier } from './certify.mjs';

export async function decide({ ev, search, spec, baseline, log = () => {} }) {
  const { tie } = spec.decision, n = search.fVals.length, f = search.fName, K = search.bVals.length;
  const t0 = performance.now();
  const base = { screen: await ev.score(baseline, 'screen') };
  const rate = (p, L) => ev.rate(p.res, base[L]);
  await search.maximize((p) => rate(p, 'screen').Q);
  const tScreen = performance.now() - t0;

  base.certify = await ev.score(baseline, 'certify');
  const bName = Object.keys(spec.design.boundary)[0];
  // certify.mjs events by lattice index: with the values (as funnel.mjs)
  const named = (e) => ({ ...e, ...(e.id !== undefined && { [f]: search.fVals[e.id] }), ...(e.k !== undefined && { [bName]: search.bVals[e.k] ?? null }) });
  const C = makeCertifier({ ev, spec, base: base.certify, log: (e) => log(named(e)) });
  await C.init();
  const added = new Map();
  const add = (i, p) => {
    if (!added.has(i)) added.set(i, C.add(i, { at: (k) => search.at(i, k), k0: p.k, K, certify: async (k) => {
      const c = await search.point(i, 'certify', k);
      return c && { ...rate(c, 'certify'), k: c.k, c };
    } }));
    return added.get(i);
  };
  const screened = async () => {
    const out = new Map();
    for (let i = 0; i < n; i++) if (search.scored.has(`screen|${i}`)) out.set(i, await search.point(i, 'screen'));
    return out;
  };
  for (;;) {
    const S = await screened();
    await Promise.all([...S].filter(([, p]) => p).map(([i, p]) => add(i, p)));
    await C.run();
    const ub = (i) => (S.get(i) ? C.bound(i) : -Infinity);
    const bound = (i) => {
      const a = [...S.keys()].filter((j) => j < i).at(-1), b = [...S.keys()].find((j) => j > i);
      return Math.max(a === undefined ? -Infinity : ub(a), b === undefined ? -Infinity : ub(b));
    };
    const fill = Array.from({ length: n }, (_, i) => i).filter((i) => !S.has(i)).map((i) => ({ i, ub: bound(i) }))
      .filter((c) => c.ub >= (1 - tie) * C.best() && c.ub > -Infinity).sort((x, y) => y.ub - x.ub);
    if (!fill.length) break;
    await Promise.all(fill.slice(0, 2).map(async ({ i, ub: u }) => {
      await search.point(i, 'screen');
      log({ ev: 'screen-fill', [f]: search.fVals[i], ub: u });
    }));
  }

  const S = await screened();
  const pts = [...C.points.values()], cert = pts.filter((p) => p.result);
  const rows = cert.map((p) => ({ p: p.result.c, J: p.result.J, Q: p.result.Q, ...C.summary(p) }));
  const Qmax = Math.max(...rows.map((r) => r.Q));
  const tied = rows.filter((r) => r.Q >= (1 - tie) * Qmax);
  const pick = tied.reduce((a, r) => (a === null || r.J > a.J ? r : a), null);
  const tCertify = performance.now() - t0 - tScreen;
  const worst = await Promise.all(tied.map(async (r) => ({ design: r.p.design, ...(await ev.worst(r.p.design, 'certify')) })));
  const row = (p, L) => p && ({ design: p.design, valid: p.res.valid, sMin: p.res.sMin, sMean: p.res.sMean,
    plateRadius: p.res.plateRadius, ...rate(p, L), Kt: p.res.stiff.stiffT, Kr: p.res.stiff.stiffR });
  const sum = (i) => (C.points.has(i) ? C.summary(C.points.get(i)) : null);
  return {
    pick: pick && row(pick.p, 'certify'), Qmax, tied: tied.map((r) => r.p.design), worst,
    screen: [...S].map(([i, p]) => ({ [f]: search.fVals[i], ...(p ? { ...row(p, 'screen'), ub0: sum(i)?.ub0 } : { none: true }) })),
    certify: rows.map((r) => ({ [f]: search.fVals[r.id], ub: r.ub, ub0: r.ub0, rays: r.rays, rise: r.rise, shifts: r.shifts, ...row(r.p, 'certify') })),
    // premise (2) broken (certify.mjs)
    boundViolations: C.violations().map(({ id, ...v }) => ({ [f]: search.fVals[id], ...v })),
    pruned: Array.from({ length: n }, (_, i) => i).filter((i) => !C.points.get(i)?.result)
      .map((i) => ({ [f]: search.fVals[i], screened: S.has(i), ...(sum(i) && { bound: sum(i).bound, ub0: sum(i).ub0, rays: sum(i).rays, proof: sum(i).proof, shifts: sum(i).shifts, rise: sum(i).rise, none: sum(i).none }) })),
    rayCount: ev.rayCount(),
    base: Object.fromEntries(Object.entries(base).map(([L, b]) => [L, { design: b.design, sMin: b.sMin,
      stiffT: b.stiff.stiffT, stiffR: b.stiff.stiffR }])),
    ms: { screen: Math.round(tScreen), certify: Math.round(tCertify), worst: Math.round(performance.now() - t0 - tScreen - tCertify) },
  };
}
