// The synthetic worlds of tests/method.test.mjs and tests/funnel.test.mjs
// (copied: those keep theirs), run through the JS search, decision and
// funnel; prints {scenario: {out, events}} without wall times. The Python
// port (design/method/, tests/method_worlds.py) must print the same
// (tests/test_method_parity.py).
//   node tests/method_worlds.mjs
import { decide } from '../design/method/decide.mjs';
import { makeFunnel } from '../design/method/funnel.mjs';
import { makeSearch } from '../design/method/search.mjs';
import { normalize } from '../design/method/spec.mjs';
import { stringify } from '../design/method/json.mjs';
import { withRays } from './fake_rays.mjs';

const BUILT = { r: 117.5, beta: 8.9, e: 5 };
const SPEC1 = {
  name: 'synthetic',
  design: { fixed: { e: 5 }, free: { r: { lo: 90, hi: 160, step: 2.5 } }, boundary: { beta: { lo: 4, hi: 29, step: 0.1 } } },
  fidelity: { screen: { dirs: 20, seed: 11, refine: 3 }, certify: { dirs: 200, seed: 11, refine: 6 } },
};
const SPEC2 = {
  name: 'synthetic-funnel',
  design: { free: { r: { lo: 90, hi: 160, step: 2.5 }, e: { lo: 0, hi: 20, step: 2.5 } }, boundary: { beta: { lo: 4, hi: 29, step: 0.1 } } },
  fidelity: { proxy: { dirs: 0, seed: 11, refine: 2 }, screen: { dirs: 20, seed: 11, refine: 3 }, certify: { dirs: 200, seed: 11, refine: 6 } },
  search: { strategy: 'funnel' },
};
const YOKES = { type: 'clearance', kind: 'leg-leg', a: 'legs/leg_0/rod_yoke/clamp_a', b: 'legs/leg_1/rod_yoke/clamp_a' };
const FORK = { type: 'collision', kind: 'leg-plate', a: 'platform/moving_plate', b: 'legs/leg_2/fork/half_a' };
const MOUNTS = { type: 'collision', kind: 'mount-mount', a: 'legs/leg_0/mount/body', b: 'legs/leg_1/mount/body' };

function world1({ none = false } = {}) {
  const thr = (r, L) => (none && r < 140 ? 1e9 : 0) + Math.ceil((Math.asin(36.4 / (2 * r)) * 180 / Math.PI - 4) / 0.1 - 1e-9) + (L === 'certify' && r === 117.5 ? 1 : 0);
  const k = (beta) => Math.round((beta - 4) / 0.1);
  const valid = (d, L) => k(d.beta) >= thr(d.r, L);
  const Q = (r) => 1 - ((r - (none ? 150 : 115)) / 20) ** 2, J = (r) => r / 120;
  const res = (d, L) => {
    const s = Math.sqrt(Math.max(Q(d.r), 1e-6) / J(d.r)) * (L === 'screen' ? 1.001 : 1);
    return { design: d, valid: valid(d, L), complete: true, sMin: s, sMean: s, plateRadius: 140, stiff: { stiffT: J(d.r), stiffR: J(d.r) + 1 } };
  };
  const fake = {
    home: async (d) => ({ home: { violation: k(d.beta) < thr(d.r, 'screen') - 15 ? { cls: 'design' } : null } }),
    coverage: async (d, L) => res(d, L),
    score: async (d, L) => (d.baseline ? { sMin: 1, stiff: { stiffT: 1, stiffR: 2 }, design: d } : res(d, L)),
    worst: async () => ({}),
    rate: (x, b) => { const J = Math.min(x.stiff.stiffT / b.stiff.stiffT, x.stiff.stiffR / b.stiff.stiffR); return { J, Q: J * (x.sMin / b.sMin) ** 2 }; },
  };
  return withRays(fake, res, { fault: (d, L) => (L === 'certify' && d.r === 117.5 && k(d.beta) === thr(117.5, 'screen') ? 3 : 0) });
}

function world2({ low = YOKES, fac = () => 1, flush = () => null } = {}) {
  const thr = (r, L) => Math.ceil((Math.asin(36.4 / (2 * r)) * 180 / Math.PI - 4) / 0.1 - 1e-9) + (L === 'certify' && r === 117.5 ? 1 : 0);
  const k = (beta) => Math.round((beta - 4) / 0.1);
  const Q = (d) => 1 - ((d.r - 115) / 20) ** 2 - ((d.e - 10) / 10) ** 2, J = (d) => (d.r / 120) * (1 + (10 - d.e) / 100);
  const scale = { proxy: 0.99, screen: 1.001, certify: 1 };
  const atHome = (d) => (k(d.beta) < thr(d.r, 'screen') && flush(d.r) ? { ...flush(d.r), cls: 'design' } : null);
  const res = (d, L) => {
    const h = atHome(d);
    if (h) return { design: d, valid: false, complete: true, sMin: 0, plateRadius: 140, home: { violation: h }, stiff: { stiffT: J(d), stiffR: 3 }, rays: [{ s: 0, stop: h }] };
    const valid = k(d.beta) >= thr(d.r, L === 'proxy' ? 'screen' : L), s = Math.sqrt(Math.max(Q(d), 1e-6) / J(d)) * scale[L] * (L === 'certify' ? fac(d.r) : 1);
    return { design: d, valid, complete: true, sMin: s, plateRadius: 140, stiff: { stiffT: J(d), stiffR: 3 },
      rays: [{ s, stop: valid ? null : { ...(d.r <= 112.5 ? low : YOKES), cls: 'design' } }, { s, stop: { type: 'joint', cls: 'range', joint: 'R1' } }] };
  };
  const levels = { proxy: {}, screen: {}, certify: {} };
  const fake = {
    levels,
    setPairs: (L, p) => { levels[L].pairs = p; },
    home: async (d) => ({ home: { violation: atHome(d) ?? (k(d.beta) < thr(d.r, 'screen') - 15 ? { cls: 'design' } : null) } }),
    coverage: async (d, L) => res(d, L),
    score: async (d, L) => res(d, L),
    worst: async () => ({}),
    rate: (x, b) => { const j = Math.min(x.stiff.stiffT / b.stiff.stiffT, x.stiff.stiffR / b.stiff.stiffR); return { J: j, Q: j * (x.sMin / b.sMin) ** 2 }; },
  };
  return withRays(fake, res, { fault: (d, L) => (L === 'certify' && d.r === 117.5 && k(d.beta) === thr(117.5, 'screen') ? 3 : 0) });
}

const strip = (x) => JSON.parse(stringify(x), (k, v) => (k === 'ms' || k === 't' ? undefined : v));
async function run(make) {
  const events = [], out = await make((e) => events.push(e));
  return strip({ out, events });
}
const B2 = { r: 120, beta: 9, e: 5 };
const scenarios = {
  decideGrid: (log) => { const ev = world1(), spec = normalize({ ...SPEC1, search: { strategy: 'grid' } }, BUILT); return decide({ ev, search: makeSearch({ ev, spec, log }), spec, baseline: { ...BUILT, baseline: true }, log }); },
  decideGolden: (log) => { const ev = world1(), spec = normalize(SPEC1, BUILT); return decide({ ev, search: makeSearch({ ev, spec, log }), spec, baseline: { ...BUILT, baseline: true }, log }); },
  decideNone: (log) => { const ev = world1({ none: true }), spec = normalize(SPEC1, BUILT); return decide({ ev, search: makeSearch({ ev, spec, log }), spec, baseline: { ...BUILT, baseline: true }, log }); },
  funnel: (log) => makeFunnel({ ev: world2(), spec: normalize(SPEC2, BUILT), log }).run(B2),
  funnelFork: (log) => makeFunnel({ ev: world2({ low: FORK }), spec: normalize({ ...SPEC2, search: { strategy: 'funnel', calibrate: 'start' } }, BUILT), log }).run(B2),
  funnelFlush: (log) => makeFunnel({ ev: world2({ low: FORK, flush: (r) => (r === 120 ? FORK : r === 115 ? MOUNTS : null) }),
    spec: normalize({ ...SPEC2, search: { strategy: 'funnel', calibrate: 'start' } }, BUILT), log }).run(B2),
  funnelFac: (log) => makeFunnel({ ev: world2({ fac: (r) => (r < 125 ? 1 - 0.05 * (125 - r) / 2.5 : 1) }), spec: normalize(SPEC2, BUILT), log }).run(B2),
};
const out = {};
for (const [name, make] of Object.entries(scenarios)) out[name] = await run(make);
console.log(stringify(out));
