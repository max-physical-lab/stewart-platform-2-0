// Ray-level evaluator methods (design/method/certify.mjs) for a synthetic
// world whose res(d, L) gives a design's level-L summary {valid, sMin,
// stiff}: n certify rays, ray i at s_min·(1 + 0.1 i) (ray 0 binds; ray
// fault(d, L) stops plate-caused when the design is invalid), the stiffness
// at every ray pose, 1.5 times that at home. The screen rays are the first two
// directions.
export function withRays(ev, res, { n = 4, fault = () => 0 } = {}) {
  const dirs = Array.from({ length: n }, (_, i) => [0, 1, 2, 3, 4, 5].map((k) => (k === i % 6 ? (i < 6 ? 1 : -1) : 0)));
  const count = { rays: 0 };
  const ray = (d, L, i) => {
    const x = res(d, L);
    return { dir: dirs[i], s: x.sMin * (1 + 0.1 * i), stop: !x.valid && i === fault(d, L) ? { type: 'clearance', cls: 'design' } : null, stab: [], refined: true };
  };
  const levels = { ...ev.levels, screen: { ...ev.levels?.screen, dirs: dirs.slice(0, 2), method: 'root' }, certify: { ...ev.levels?.certify, dirs, method: 'root' } };
  return {
    count,
    ev: {
      ...ev, levels, workers: 2,
      rayCount: () => ({ run: { certify: count.rays }, reused: {} }),
      rays: async (d, L, idx) => { count.rays += idx.length; const out = new Array(levels[L].dirs.length).fill(null); for (const i of idx) out[i] = ray(d, L, i); return out; },
      peek: async (d, L) => (L === 'screen' ? levels.screen.dirs.map((_, i) => ray(d, 'screen', i)) : new Array(n).fill(null)),
      ik: async () => dirs.map(() => ({ s: Infinity, stop: null })),
      stiffEach: async (d, poses) => {
        const x = res(d, 'certify');
        return poses.map((p) => { const h = p.every((v) => v === 0) ? 1.5 : 1; return { stiffT: x.stiff.stiffT * h, stiffR: x.stiff.stiffR * h }; });
      },
      coverage: async (d, L, o) => {
        const c = await ev.coverage(d, L, o);
        return L === 'certify' ? { ...c, rays: dirs.map((_, i) => ray(d, L, i)) } : c;
      },
    },
  };
}
