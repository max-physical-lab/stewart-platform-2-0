// design/method/certify.mjs on synthetic evaluators (no meshes): the bound
// never falls below the certify Q and tightens to it as rays run; a point
// whose certify boundary is one β step above the screen's, with a higher Q
// there, is not dropped on the lower design's bound (premise (2) guard).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeCertifier } from '../design/method/certify.mjs';
import { decide } from '../design/method/decide.mjs';
import { makeSearch } from '../design/method/search.mjs';
import { normalize } from '../design/method/spec.mjs';
import { withRays } from './fake_rays.mjs';

const SPEC = {
  name: 'synthetic-certify',
  design: { fixed: { e: 5 }, free: { r: { lo: 110, hi: 130, step: 5 } }, boundary: { beta: { lo: 4, hi: 29, step: 0.1 } } },
  fidelity: { screen: { dirs: 0, seed: 11, refine: 3 }, certify: { dirs: 0, seed: 11, refine: 6 } },
  search: { strategy: 'grid' },
};
const BUILT = { r: 120, beta: 9, e: 5 };

// One design, six rays: s_i and per-ray stiffness chosen so that the binding
// s and the binding stiffness sit on different, late rays.
test('the bound stays above the certify Q and reaches it once every ray ran', async () => {
  const S = [0.9, 0.8, 0.95, 0.6, 1.2, 0.85], K = [1.3, 1.1, 1.2, 1.25, 0.9, 1.4];
  const dirs = S.map((_, i) => [0, 1, 2, 3, 4, 5].map((k) => (k === i ? 1 : 0)));
  const ray = (i) => ({ dir: dirs[i], s: S[i], stop: null, stab: [], refined: true });
  const at = (p) => { const i = p.findIndex((v) => v !== 0); return i < 0 ? 2 : K[i]; }; // home stiffest
  const ev = {
    levels: { screen: { dirs: [] }, certify: { dirs, method: 'root' } }, workers: 1,
    home: async () => ({ home: { violation: null } }),
    ik: async () => S.map((s) => ({ s: s + 0.3 })),
    peek: async () => S.map(() => null),
    rays: async (d, L, idx) => { const out = S.map(() => null); for (const i of idx) out[i] = ray(i); return out; },
    stiffEach: async (d, poses) => poses.map((p) => ({ stiffT: at(p), stiffR: 2 * at(p) })),
    coverage: async () => ({ rays: dirs.map((_, i) => ray(i)) }),
  };
  const spec = normalize(SPEC, BUILT), base = { design: BUILT, sMin: 1, stiff: { stiffT: 1, stiffR: 2 } };
  const exact = Math.min(...K) * Math.min(...S) ** 2;
  const C = makeCertifier({ ev, spec, base });
  await C.init();
  const p = await C.add('x', { at: () => ({ r: 120 }), k0: 0, K: 1, certify: async () => ({ Q: exact, J: Math.min(...K), k: 0 }) });
  await C.run();
  assert.equal(p.result.Q, exact);
  assert.ok(p.history.length >= 4, 'two rays per step (one worker, one open point)');
  for (const [m, b] of p.history.entries()) {
    assert.ok(b >= exact * (1 - 1e-12), `bound ${b} below the certify Q ${exact}`);
    if (m) assert.ok(b <= p.history[m - 1] * (1 + 1e-12), 'never loosens');
  }
  assert.ok(Math.abs(p.history.at(-1) - exact) < 1e-12, 'every ray run: the bound is the certify Q');
  assert.ok(p.history[0] > exact * 1.5, 'before any ray: home and the IK caps only');
});

// r 120: certify-invalid at its screen boundary through a certify-only ray
// (the last of four), and one β step up Q is higher (0.99, in the band of
// r 115's 1.0) and J too: the tie rule must pick it. Its bound at the screen
// boundary alone (0.975) is below the band.
test('a point is not dropped while the next β could carry a higher Q', async () => {
  const k = (beta) => Math.round((beta - 4) / 0.1), thrS = (r) => k(9);
  const thr = (r, L) => thrS(r) + (L === 'certify' && r === 120 ? 1 : 0);
  const q = { 110: 0.8, 115: 1, 120: 0.975, 125: 0.9, 130: 0.7 };
  const Q = (d) => q[d.r] + (d.r === 120 ? 0.15 * (d.beta - 9) : 0), J = (d) => d.r / 120;
  const res = (d, L) => (d.baseline ? { design: d, valid: true, complete: true, sMin: 1, stiff: { stiffT: 1, stiffR: 2 } }
    : { design: d, valid: k(d.beta) >= thr(d.r, L), complete: true, sMin: Math.sqrt(Q(d) / J(d)), stiff: { stiffT: J(d), stiffR: 2 * J(d) + 1 } });
  const fake = {
    home: async (d) => ({ home: { violation: k(d.beta) < thrS(d.r) - 15 ? { cls: 'design' } : null } }),
    coverage: async (d, L) => res(d, L),
    score: async (d, L) => res(d, L),
    worst: async () => ({}),
    rate: (x, b) => { const j = Math.min(x.stiff.stiffT / b.stiff.stiffT, x.stiff.stiffR / b.stiff.stiffR); return { J: j, Q: j * (x.sMin / b.sMin) ** 2 }; },
  };
  const { ev } = withRays(fake, res, { fault: (d, L) => (L === 'certify' && d.r === 120 && k(d.beta) === thrS(120) ? 3 : 0) });
  const spec = normalize(SPEC, BUILT);
  const out = await decide({ ev, search: makeSearch({ ev, spec }), spec, baseline: { ...BUILT, baseline: true } });
  assert.equal(out.pick.design.r, 120);
  assert.equal(out.pick.design.beta, 9.1, 'certified one step above its screen boundary');
  const row = out.certify.find((r) => r.r === 120);
  assert.deepEqual(row.shifts, [{ from: k(9), to: k(9.1) }]);
  assert.equal(row.rise, 1, 'one step above: premise (2) holds');
  assert.deepEqual(out.boundViolations, []);
  assert.ok(out.certify.length < 5, `${out.certify.length} of 5 points certified`);
});
