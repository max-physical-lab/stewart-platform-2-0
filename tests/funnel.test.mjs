// design/method/funnel.mjs on a synthetic two-variable world (no meshes):
// calibration finds the deciding pair, the proxy search and the mesh-level
// polls reach the brute-force decision (tie rule included) with far fewer
// evaluations than the whole lattice.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeFunnel } from '../design/method/funnel.mjs';
import { pairOf } from '../design/method/pairs.mjs';
import { lattice, normalize } from '../design/method/spec.mjs';
import { withRays } from './fake_rays.mjs';

const BUILT = { r: 117.5, beta: 8.9, e: 5 };
const SPEC = {
  name: 'synthetic-funnel',
  design: { free: { r: { lo: 90, hi: 160, step: 2.5 }, e: { lo: 0, hi: 20, step: 2.5 } }, boundary: { beta: { lo: 4, hi: 29, step: 0.1 } } },
  fidelity: { proxy: { dirs: 0, seed: 11, refine: 2 }, screen: { dirs: 20, seed: 11, refine: 3 }, certify: { dirs: 200, seed: 11, refine: 6 } },
  search: { strategy: 'funnel' },
};
const YOKES = { type: 'clearance', kind: 'leg-leg', a: 'legs/leg_0/rod_yoke/clamp_a', b: 'legs/leg_1/rod_yoke/clamp_a' };
const FORK = { type: 'collision', kind: 'leg-plate', a: 'platform/moving_plate', b: 'legs/leg_2/fork/half_a' };
const MOUNTS = { type: 'collision', kind: 'mount-mount', a: 'legs/leg_0/mount/body', b: 'legs/leg_1/mount/body' };

// β*(r) as in tests/method.test.mjs; Q peaks at (115, 10); J grows with r, falls with e.
// low: the pair that stops the invalid designs at r <= 112.5 (default the
// yokes); fac(r) <= 1 scales the certify level's s (more rays, lower s);
// flush(r): a stop that makes home itself collide just below the boundary.
function world({ low = YOKES, fac = () => 1, flush = () => null } = {}) {
  const thr = (r, L) => Math.ceil((Math.asin(36.4 / (2 * r)) * 180 / Math.PI - 4) / 0.1 - 1e-9) + (L === 'certify' && r === 117.5 ? 1 : 0);
  const k = (beta) => Math.round((beta - 4) / 0.1);
  const Q = (d) => 1 - ((d.r - 115) / 20) ** 2 - ((d.e - 10) / 10) ** 2, J = (d) => (d.r / 120) * (1 + (10 - d.e) / 100);
  const scale = { proxy: 0.99, screen: 1.001, certify: 1 }, calls = { proxy: 0, screen: 0, certify: 0 };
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
      coverage: async (d, L) => { calls[L]++; return res(d, L); },
      score: async (d, L) => res(d, L),
      worst: async () => ({}),
      rate: (x, b) => { const j = Math.min(x.stiff.stiffT / b.stiff.stiffT, x.stiff.stiffR / b.stiff.stiffR); return { J: j, Q: j * (x.sMin / b.sMin) ** 2 }; },
  };
  // the certify-only invalid β of r 117.5 stops on a certify-only ray (3)
  const ev = withRays(fake, res, { fault: (d, L) => (L === 'certify' && d.r === 117.5 && k(d.beta) === thr(117.5, 'screen') ? 3 : 0) });
  return { calls, thr, Q, J, res, ev };
}

test('the funnel reaches the brute-force decision on a fraction of the lattice', async () => {
  const w = world(), spec = normalize(SPEC, BUILT), events = [];
  const out = await makeFunnel({ ev: w.ev, spec, log: (e) => events.push(e) }).run({ r: 120, beta: 9, e: 5 });
  const adds = events.filter((e) => e.ev === 'certify-add');
  assert.ok(adds.length && adds.every((e) => [e.r, e.e].every(Number.isFinite) && e.beta === +(4 + 0.1 * e.k).toFixed(6)), 'certify events named by value');
  assert.deepEqual(out.calibration.pairs, [pairOf(YOKES)], 'the yoke pair decides');
  assert.deepEqual(out.calibration.misses, []);
  // brute force at the certify level, same tie rule
  const base = { stiff: { stiffT: (120 / 120) * 1.05, stiffR: 3 }, sMin: Math.sqrt((1 - 0.0625 - 0.25) / 1.05) };
  const all = [];
  for (const r of lattice(spec.design.free.r)) {
    for (const e of lattice(spec.design.free.e)) {
      const beta = +(4 + 0.1 * w.thr(r, 'certify')).toFixed(6), d = { ...spec.design.fixed, r, e, beta };
      const x = { stiff: { stiffT: w.J(d), stiffR: 3 }, sMin: Math.sqrt(Math.max(w.Q(d), 1e-6) / w.J(d)) };
      all.push({ d, ...w.ev.rate(x, base) });
    }
  }
  const Qmax = Math.max(...all.map((x) => x.Q)), tied = all.filter((x) => x.Q >= 0.98 * Qmax);
  const best = tied.reduce((a, x) => (x.J > a.J ? x : a));
  assert.deepEqual({ r: out.pick.design.r, e: out.pick.design.e, beta: out.pick.design.beta }, { r: best.d.r, e: best.d.e, beta: best.d.beta });
  assert.equal(out.local, true);
  assert.deepEqual(out.atBound, []);
  const n = all.length;
  assert.ok(w.calls.screen < n, `${w.calls.screen} screen evaluations for ${n} lattice points`);
  assert.deepEqual(out.boundViolations, []);
});

test('every mesh screen reports the deciding pairs the proxy lacks', async () => {
  const w = world({ low: FORK }), spec = normalize({ ...SPEC, search: { strategy: 'funnel', calibrate: 'start' } }, BUILT);
  const out = await makeFunnel({ ev: w.ev, spec }).run({ r: 120, beta: 9, e: 5 });
  assert.deepEqual(out.calibration.pairs, [pairOf(YOKES)], 'calibrated at the start (r 120) only');
  assert.deepEqual(out.calibration.misses, [pairOf(FORK)], 'the screen below r 115 met the fork');
});

// A design whose home collides carries that stop on every ray: it calibrates
// (the pair is in reach near the boundary) but is no miss later (the proxy's
// home check is the full one).
test('home collisions calibrate but are no misses', async () => {
  const w = world({ low: FORK, flush: (r) => (r === 120 ? FORK : r === 115 ? MOUNTS : null) });
  const spec = normalize({ ...SPEC, search: { strategy: 'funnel', calibrate: 'start' } }, BUILT);
  const out = await makeFunnel({ ev: w.ev, spec }).run({ r: 120, beta: 9, e: 5 });
  assert.deepEqual(out.calibration.pairs, [pairOf(FORK)], 'r 120 collides at home just below its boundary');
  assert.deepEqual(out.calibration.misses, [pairOf(YOKES)], 'mid-ray yokes above r 112.5 are misses; r 115 home mounts are not');
  assert.deepEqual(out.calibration.homeOnly, [pairOf(MOUNTS)], 'but they are listed');
});

// The certify level ranks differently from the screen (here: s drops 5 % per
// 2.5 mm below r 125), so the screen optimum's neighborhood is not the
// certified one's: the pick's neighbors are screened and certified until it
// stands. Brute force over the lattice at the certify level, same tie rule.
test('certify-level polls move the pick to the certified optimum', async () => {
  const w = world({ fac: (r) => (r < 125 ? 1 - 0.05 * (125 - r) / 2.5 : 1) }), spec = normalize(SPEC, BUILT);
  const B = { r: 120, beta: 9, e: 5 };
  const out = await makeFunnel({ ev: w.ev, spec }).run(B);
  const base = w.res(B, 'certify'), all = [];
  for (const r of lattice(spec.design.free.r)) {
    for (const e of lattice(spec.design.free.e)) {
      const d = { ...spec.design.fixed, r, e, beta: +(4 + 0.1 * w.thr(r, 'certify')).toFixed(6) };
      all.push({ d, ...w.ev.rate(w.res(d, 'certify'), base) });
    }
  }
  const Qmax = Math.max(...all.map((x) => x.Q)), best = all.filter((x) => x.Q >= 0.98 * Qmax).reduce((a, x) => (x.J > a.J ? x : a));
  assert.deepEqual({ r: out.pick.design.r, e: out.pick.design.e }, { r: best.d.r, e: best.d.e });
  assert.ok(out.pick.design.r > 120, 'the screen optimum (r 115) is not the pick');
  assert.deepEqual(out.boundViolations, []);
});
