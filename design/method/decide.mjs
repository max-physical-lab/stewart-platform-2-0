// The decision with a certificate. Screen: maximize Q over the free lattice
// (search.maximize). Certify: best-first over upper bounds. A screened
// boundary design's Q at the certify fidelity is bounded by its screen
// figures against the certify baseline:
//   Q_C <= min(Kt_S/Kt_b, Kr_S/Kr_b) · ((s_min,S + Δs)/s_min,b)²,
//   Δs = STEP/2^refine_S   (screen bisection resolution: the screen s is the
//   last clear sample, so the true stop lies below s + Δs)
// taking the stiffness over the screen's fewer rays (poses) and lower b as no
// worse than over the certify rays — checked on every certified design
// (`boundViolations`). An unscreened lattice point is bounded, Q being
// unimodal along the boundary, by its screened neighbors. Every point whose
// bound reaches (1 - tie)·(best certified Q) is screened and certified, so
// the tie set at the certify level is complete; the pick is the highest J
// in it (decision rule of design/method/spec.mjs).
const STEP = 0.1; // evaluate.mjs walk step

export async function decide({ ev, search, spec, baseline, log = () => {} }) {
  const { tie } = spec.decision, n = search.fVals.length;
  const t0 = performance.now();
  const base = { screen: await ev.score(baseline, 'screen') };
  const rate = (p, L) => ev.rate(p.res, base[L]);
  await search.maximize((p) => rate(p, 'screen').Q);
  const tScreen = performance.now() - t0;

  base.certify = await ev.score(baseline, 'certify');
  const ds = STEP / 2 ** spec.fidelity.screen.refine;
  const up = (p) => {
    const b = base.certify, r = p.res;
    return Math.min(r.stiff.stiffT / b.stiff.stiffT, r.stiff.stiffR / b.stiff.stiffR) * ((r.sMin + ds) / b.sMin) ** 2;
  };
  const screened = async () => {
    const out = new Map();
    for (let i = 0; i < n; i++) if (search.scored.has(`screen|${i}`)) out.set(i, await search.point(i, 'screen'));
    return out;
  };
  const cert = new Map(); // i -> {p, J, Q} | null
  let best = -Infinity;
  for (;;) {
    const S = await screened();
    const bound = (i) => {
      if (S.has(i)) return S.get(i) ? up(S.get(i)) : -Infinity;
      const a = [...S.keys()].filter((j) => j < i).at(-1), b = [...S.keys()].find((j) => j > i);
      return Math.max(a === undefined ? -Infinity : bound(a), b === undefined ? -Infinity : bound(b));
    };
    const open = Array.from({ length: n }, (_, i) => i).filter((i) => !cert.has(i))
      .map((i) => ({ i, ub: bound(i) })).filter((c) => c.ub >= (1 - tie) * best && c.ub > -Infinity)
      .sort((x, y) => y.ub - x.ub);
    if (!open.length) break;
    const batch = open.slice(0, 2);
    await Promise.all(batch.map(async ({ i, ub }) => {
      if (!S.has(i)) { await search.point(i, 'screen'); log({ ev: 'screen-fill', [search.fName]: search.fVals[i], ub }); return; }
      const p = await search.point(i, 'certify');
      const r = p && rate(p, 'certify');
      cert.set(i, p && { p, ...r, ub });
      if (r) best = Math.max(best, r.Q);
      log({ ev: 'certified', [search.fName]: search.fVals[i], ub, Q: r?.Q ?? null, J: r?.J ?? null });
    }));
  }

  const S = await screened();
  const rows = [...cert.values()].filter(Boolean);
  const Qmax = Math.max(...rows.map((r) => r.Q));
  const tied = rows.filter((r) => r.Q >= (1 - tie) * Qmax);
  const pick = tied.reduce((a, r) => (a === null || r.J > a.J ? r : a), null);
  const row = (p, L) => p && ({ design: p.design, valid: p.res.valid, sMin: p.res.sMin, sMean: p.res.sMean,
    plateRadius: p.res.plateRadius, ...rate(p, L), Kt: p.res.stiff.stiffT, Kr: p.res.stiff.stiffR });
  return {
    pick: pick && row(pick.p, 'certify'), Qmax, tied: tied.map((r) => r.p.design),
    screen: [...S].map(([i, p]) => ({ [search.fName]: search.fVals[i], ...(p ? row(p, 'screen') : { none: true }) })),
    certify: [...cert].map(([i, c]) => ({ [search.fName]: search.fVals[i], ub: c?.ub ?? null, ...(c ? row(c.p, 'certify') : { none: true }) })),
    // a certified design whose certify Q exceeds its bound breaks the bound's premise
    boundViolations: rows.filter((r) => r.Q > r.ub * (1 + 1e-9)).map((r) => ({ design: r.p.design, Q: r.Q, ub: r.ub })),
    pruned: Array.from({ length: n }, (_, i) => i).filter((i) => !cert.has(i))
      .map((i) => ({ [search.fName]: search.fVals[i], screened: S.has(i) })),
    base: Object.fromEntries(Object.entries(base).map(([L, b]) => [L, { design: b.design, sMin: b.sMin,
      stiffT: b.stiff.stiffT, stiffR: b.stiff.stiffR }])),
    ms: { screen: Math.round(tScreen), certify: Math.round(performance.now() - t0 - tScreen) },
  };
}
