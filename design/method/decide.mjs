// The decision with a certificate. Screen: maximize Q over the free lattice
// (search.maximize). Certify: best-first over upper bounds. A screened
// boundary design's Q at the certify fidelity is bounded with the certify
// baseline b by
//   Q_C <= min(Kt_S/Kt_b, Kr_S/Kr_b) · (s_up / s_min,b)²
//   s_up = min(s_min,S + Δs, min over the certify rays of the IK-only stop)
// Δs = STEP/2^refine_S (the screen s is the last clear sample, so the true
// stop lies below s + Δs); the IK-only stop bounds every ray's s (rays.mjs).
// The stiffness over the screen's fewer rays is taken as no lower than over
// the certify rays, and the bound is taken at the screen's boundary value
// (the certify one is equal or a step above) — both checked on every
// certified design (`boundViolations`). An unscreened lattice point is
// bounded, Q being unimodal along the boundary, by its screened neighbors.
// Every point whose bound reaches (1 - tie)·(best certified Q) is screened
// and certified, so the certify-level tie set is complete; the pick is the
// highest J in it (design/method/spec.mjs). The pick and its ties then get
// the adaptive worst-direction search (evaluator.worst).
import { STEP } from './rays.mjs';

export async function decide({ ev, search, spec, baseline, log = () => {} }) {
  const { tie } = spec.decision, n = search.fVals.length, f = search.fName;
  const t0 = performance.now();
  const base = { screen: await ev.score(baseline, 'screen') };
  const rate = (p, L) => ev.rate(p.res, base[L]);
  await search.maximize((p) => rate(p, 'screen').Q);
  const tScreen = performance.now() - t0;

  base.certify = await ev.score(baseline, 'certify');
  const ds = STEP / 2 ** spec.fidelity.screen.refine, bounds = new Map();
  const up = (i, p) => {
    // the IK-only stop bounds s only for root rays (the walk may step over a short violation)
    if (!bounds.has(i)) bounds.set(i, (spec.fidelity.certify.method === 'root' ? ev.ikMin(p.design, 'certify') : Promise.resolve(Infinity)).then((sIK) => {
      const b = base.certify, r = p.res, s = Math.min(r.sMin + ds, sIK);
      return { ub: Math.min(r.stiff.stiffT / b.stiff.stiffT, r.stiff.stiffR / b.stiff.stiffR) * (s / b.sMin) ** 2, sIK };
    }));
    return bounds.get(i);
  };
  const screened = async () => {
    const out = new Map();
    for (let i = 0; i < n; i++) if (search.scored.has(`screen|${i}`)) out.set(i, await search.point(i, 'screen'));
    return out;
  };
  const cert = new Map(); // i -> {p, J, Q, ub} | null
  let best = -Infinity;
  for (;;) {
    const S = await screened(), ub = new Map();
    await Promise.all([...S].map(async ([i, p]) => ub.set(i, p ? (await up(i, p)).ub : -Infinity)));
    const bound = (i) => {
      if (S.has(i)) return ub.get(i);
      const a = [...S.keys()].filter((j) => j < i).at(-1), b = [...S.keys()].find((j) => j > i);
      return Math.max(a === undefined ? -Infinity : ub.get(a), b === undefined ? -Infinity : ub.get(b));
    };
    const open = Array.from({ length: n }, (_, i) => i).filter((i) => !cert.has(i))
      .map((i) => ({ i, ub: bound(i) })).filter((c) => c.ub >= (1 - tie) * best && c.ub > -Infinity)
      .sort((x, y) => y.ub - x.ub);
    if (!open.length) break;
    await Promise.all(open.slice(0, 2).map(async ({ i, ub: u }) => {
      if (!S.has(i)) { await search.point(i, 'screen'); log({ ev: 'screen-fill', [f]: search.fVals[i], ub: u }); return; }
      const p = await search.point(i, 'certify'), r = p && rate(p, 'certify');
      cert.set(i, p && { p, ...r, ub: u });
      if (r) best = Math.max(best, r.Q);
      log({ ev: 'certified', [f]: search.fVals[i], ub: u, Q: r?.Q ?? null, J: r?.J ?? null });
    }));
  }

  const S = await screened();
  const rows = [...cert.values()].filter(Boolean);
  const Qmax = Math.max(...rows.map((r) => r.Q));
  const tied = rows.filter((r) => r.Q >= (1 - tie) * Qmax);
  const pick = tied.reduce((a, r) => (a === null || r.J > a.J ? r : a), null);
  const tCertify = performance.now() - t0 - tScreen;
  const worst = await Promise.all(tied.map(async (r) => ({ design: r.p.design, ...(await ev.worst(r.p.design, 'certify')) })));
  const row = (p, L) => p && ({ design: p.design, valid: p.res.valid, sMin: p.res.sMin, sMean: p.res.sMean,
    plateRadius: p.res.plateRadius, ...rate(p, L), Kt: p.res.stiff.stiffT, Kr: p.res.stiff.stiffR });
  const bounded = new Map(await Promise.all([...bounds].map(async ([i, b]) => [i, await b])));
  return {
    pick: pick && row(pick.p, 'certify'), Qmax, tied: tied.map((r) => r.p.design), worst,
    screen: [...S].map(([i, p]) => ({ [f]: search.fVals[i], ...(p ? { ...row(p, 'screen'), ...bounded.get(i) } : { none: true }) })),
    certify: [...cert].map(([i, c]) => ({ [f]: search.fVals[i], ub: c?.ub ?? null, ...(c ? row(c.p, 'certify') : { none: true }) })),
    // a certified design whose certify Q exceeds its bound breaks the bound's premises
    boundViolations: rows.filter((r) => r.Q > r.ub * (1 + 1e-9)).map((r) => ({ design: r.p.design, Q: r.Q, ub: r.ub })),
    pruned: Array.from({ length: n }, (_, i) => i).filter((i) => !cert.has(i))
      .map((i) => ({ [f]: search.fVals[i], screened: S.has(i) })),
    base: Object.fromEntries(Object.entries(base).map(([L, b]) => [L, { design: b.design, sMin: b.sMin,
      stiffT: b.stiff.stiffT, stiffR: b.stiff.stiffR }])),
    ms: { screen: Math.round(tScreen), certify: Math.round(tCertify), worst: Math.round(performance.now() - t0 - tScreen - tCertify) },
  };
}
