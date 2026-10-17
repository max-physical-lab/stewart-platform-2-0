// Ray-level evaluator methods (design/method/certify.mjs) for a synthetic
// world whose res(d, L) gives a design's level-L summary {valid, sMin,
// stiff}. The screen runs the first two of n directions: the same ray at both
// levels (unrefined, so the certify level reuses it), ray i at the screen's
// s_min·(1 + 0.1 i); the other directions are certify-only, ray i at the
// certify s_min·(1 + 0.1 (i - 2)) — so a world keeps the certify s_min at most
// the screen's. Ray fault(d, L) stops plate-caused when the design is invalid
// at L (a certify-only ray for a design only the certify level rejects). The
// stiffness is res's at every ray pose and 1.5 times that at home.
export function withRays(ev, res, { n = 4, fault = () => 0 } = {}) {
  const dirs = Array.from({ length: n }, (_, i) => [0, 1, 2, 3, 4, 5].map((k) => (k === i % 6 ? (i < 6 ? 1 : -1) : 0)));
  const count = { rays: 0 };
  const ray = (d, L, i) => {
    if (L === 'certify') { // the world's premises (above; and the screen's invalid designs are the certify's too)
      const c = res(d, 'certify'), s = res(d, 'screen'), f = fault(d, 'certify'), fs = fault(d, 'screen');
      if (!(c.sMin <= s.sMin)) throw new Error(`fake_rays: certify s_min ${c.sMin} not at most the screen's ${s.sMin}`);
      if (!s.valid && c.valid) throw new Error('fake_rays: a design the screen rejects is valid at the certify level');
      if (!s.valid && !(Number.isInteger(fs) && fs >= 0 && fs < 2)) throw new Error(`fake_rays: screen stop ray ${fs}: one of the shared two`);
      if (!c.valid && s.valid && !(Number.isInteger(f) && f >= 2 && f < n))
        throw new Error(`fake_rays: stop ray ${f}: a certify-only one (2..n-1) for a design only the certify level rejects`);
    }
    const M = i < 2 ? 'screen' : L, x = res(d, M);
    return { dir: dirs[i], s: x.sMin * (1 + 0.1 * (i < 2 ? i : i - 2)), stop: !x.valid && i === fault(d, M) ? { type: 'clearance', cls: 'design' } : null,
      stab: [], refined: i >= 2 };
  };
  const levels = { ...ev.levels, screen: { ...ev.levels?.screen, dirs: dirs.slice(0, 2), method: 'root' }, certify: { ...ev.levels?.certify, dirs, method: 'root' } };
  return {
    ...ev, levels, workers: 2,
    rayCount: () => ({ run: { certify: count.rays }, reused: {} }),
    rays: async (d, L, idx) => { count.rays += idx.length; const out = new Array(levels[L].dirs.length).fill(null); for (const i of idx) out[i] = ray(d, L, i); return out; },
    peek: async (d, L) => (L === 'screen' ? levels.screen.dirs.map((_, i) => ray(d, L, i)) : dirs.map((_, i) => (i < 2 ? ray(d, L, i) : null))),
    ik: async () => dirs.map(() => ({ s: Infinity, stop: null })),
    stiffEach: async (d, poses) => {
      const x = res(d, 'certify');
      return poses.map((p) => { const h = p.every((v) => v === 0) ? 1.5 : 1; return { stiffT: x.stiff.stiffT * h, stiffR: x.stiff.stiffR * h }; });
    },
    coverage: async (d, L, o) => {
      const c = await ev.coverage(d, L, o);
      return L === 'certify' ? { ...c, rays: dirs.map((_, i) => ray(d, L, i)) } : c;
    },
  };
}
