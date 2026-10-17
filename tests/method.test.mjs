// design/method: spec normalization and the search/decision logic on a
// synthetic evaluator (no meshes): boundary tracking finds every threshold,
// the golden-section search and the certificate reach the brute-force
// decision, and the tie rule picks the stiffer design.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join, normalize as norm } from 'node:path';
import { fileURLToPath } from 'node:url';
import { KEYS_ONLY, SOURCES } from '../design/method/cache.mjs';
import { decide } from '../design/method/decide.mjs';
import { makeSearch } from '../design/method/search.mjs';
import { keyDesign, makeEvaluator } from '../design/method/evaluator.mjs';
import { canonical, designKey, lattice, normalize, specHash } from '../design/method/spec.mjs';
import { withRays } from './fake_rays.mjs';

const BUILT = { r: 117.5, beta: 8.9, e: 5 };
const SPEC = {
  name: 'synthetic',
  design: { fixed: { e: 5 }, free: { r: { lo: 90, hi: 160, step: 2.5 } }, boundary: { beta: { lo: 4, hi: 29, step: 0.1 } } },
  fidelity: { screen: { dirs: 20, seed: 11, refine: 3 }, certify: { dirs: 200, seed: 11, refine: 6 } },
};

test('lattices land on decimal values; specs are normalized, checked and hashed', () => {
  assert.deepEqual(lattice({ lo: 8.5, hi: 9, step: 0.1 }), [8.5, 8.6, 8.7, 8.8, 8.9, 9]);
  assert.equal(lattice({ lo: 90, hi: 160, step: 2.5 }).length, 29);
  const s = normalize(SPEC, BUILT);
  assert.deepEqual(s.task, { half: [25, 25, 25, 15, 15, 20], clear: 1.5 });
  assert.equal(s.objective.baseline, 'built');
  assert.equal(s.decision.tie, 0.02);
  assert.equal(specHash(s), specHash(normalize({ ...SPEC, notes: 'other words', run: { workers: 3 } }, BUILT)), 'notes and run are not hashed');
  assert.notEqual(specHash(s), specHash(normalize({ ...SPEC, decision: { tie: 0.03 } }, BUILT)));
  assert.ok(canonical(s).indexOf('"boundary"') < canonical(s).indexOf('"free"'), 'sorted keys');
  assert.throws(() => normalize({ ...SPEC, name: 'Bad Name' }, BUILT), /kebab-case/);
  assert.throws(() => normalize({ ...SPEC, extra: 1 }, BUILT), /unknown key/);
  assert.throws(() => normalize({ ...SPEC, design: { ...SPEC.design, fixed: { q: 1 } } }, BUILT), /unknown parameter q/);
  assert.throws(() => normalize({ ...SPEC, design: { ...SPEC.design, fixed: { r: 100 } } }, BUILT), /listed twice/);
  assert.throws(() => normalize({ ...SPEC, design: { ...SPEC.design, free: { r: { lo: 2, hi: 1, step: 1 } } } }, BUILT), /hi/);
  assert.throws(() => normalize({ ...SPEC, design: { ...SPEC.design, fixed: {}, free: { ...SPEC.design.free, e: { lo: 0, hi: 5, step: 1 } } } }, BUILT), /exactly one free/);
  assert.throws(() => normalize({ ...SPEC, search: { strategy: 'funnel' } }, BUILT), /needs fidelity.proxy/);
  assert.throws(() => normalize({ ...SPEC, search: { strategy: 'grid', top: 3 } }, BUILT), /unknown key/);
  assert.throws(() => normalize({ ...SPEC, fidelity: { ...SPEC.fidelity, screen: { ...SPEC.fidelity.screen, seed: 0 } } }, BUILT), /seed/);
  assert.throws(() => normalize({ ...SPEC, fidelity: { ...SPEC.fidelity, screen: { ...SPEC.fidelity.screen, method: 'walk', verify: 0.1 } } }, BUILT), /only for method root/);
  assert.throws(() => normalize({ ...SPEC, fidelity: { ...SPEC.fidelity, certify: { ...SPEC.fidelity.certify, refine: 2 } } }, BUILT), /refine/, 'certify bisects at least as finely');
  assert.equal(s.fidelity.screen.method, 'root');
  assert.equal(s.fidelity.screen.verify, 0.25);
  assert.equal(designKey({ r: 117.5, beta: 8.9, e: 5, baseline: true }), 'beta=8.900000/e=5.000000/r=117.500000');
});

// The built twin of docs/mechanics.md §7.4: its r and β share the key of the
// lattice point r 117.5, β 8.9.
const TWIN = { r: 117.49999996365177, beta: 8.900000008421681, e: 5 };
test('keyDesign: the design a key names, the built value where the key is the built one', () => {
  const lattice = { r: 117.5, beta: 8.9, e: 5 }, noise = { r: 117.50000000000001, beta: 8.900000000000002, e: 5.0000004 };
  assert.deepEqual(keyDesign(lattice, TWIN), TWIN, 'the lattice point is the built twin');
  assert.deepEqual(keyDesign(noise, TWIN), TWIN);
  assert.deepEqual(keyDesign({ r: 120.00000004, beta: 9.1, baseline: true }, TWIN), { r: 120, beta: 9.1, baseline: true }, 'others: 6 decimals; not a parameter: kept');
  assert.deepEqual(keyDesign({ r: 117.4999994, beta: 8.9 }, TWIN), { r: 117.499999, beta: TWIN.beta }, 'per parameter');
  assert.deepEqual(keyDesign(lattice, null), lattice, 'no built twin: 6 decimals');
  for (const d of [lattice, noise, { r: 92.5, beta: 23.400000000000002, e: 4.9999996 }, TWIN]) {
    assert.equal(designKey(keyDesign(d, TWIN)), designKey(d), 'same key');
    assert.deepEqual(keyDesign(keyDesign(d, TWIN), TWIN), keyDesign(d, TWIN), 'a fixed point');
  }
  assert.throws(() => keyDesign({ r: NaN }, TWIN), /design r/);
  assert.deepEqual([designKey({ e: -1e-7 }), designKey({ e: 1e-7 }), designKey(keyDesign({ e: -1e-7 }, TWIN))], ['e=0.000000', 'e=0.000000', 'e=0.000000'], '-0 is 0');
  assert.ok(Object.is(keyDesign({ e: -1e-7 }, null).e, 0));
});

// The evaluator hands the pool its key's design, so the results cached under
// a key are of one geometry whichever design asked first.
test('every evaluator task carries the design its key names', async () => {
  const tasks = [], m = new Map();
  const pool = { size: 1, cancel() {}, run: async (t) => { tasks.push(t); return t.kind === 'home' ? { home: { violation: null }, plateRadius: 1 } : { stiffness: t.poses.map(() => ({ stiffT: 1, stiffR: 1 })) }; } };
  const cache = { get: (k) => m.get(JSON.stringify(k)), set: (k, v) => m.set(JSON.stringify(k), v) };
  const ev = makeEvaluator({ pool, cache, spec: normalize(SPEC, TWIN), built: TWIN, legs: 6 });
  await ev.home({ r: 117.5, beta: 8.9, e: 5 });
  await ev.home(TWIN); // the same key: cached
  await ev.stiffEach({ r: 120.0000001, beta: 9, e: 5 }, [[0, 0, 0, 0, 0, 0]]);
  assert.deepEqual(tasks.map((t) => [t.kind, t.design]), [['home', TWIN], ['stiffness', { r: 120, beta: 9, e: 5 }]]);
});

// Synthetic world: b*(r) = smallest β with chord 2r·sin β >= 36.4 mm (≈ the
// plate study), one more 0.1° at the certify level for r = 117.5 (a ray the
// screen lacks); Q along the boundary peaks near r = 115; J grows with r.
// none: no valid β below r = 140 (Q is then -Inf there).
function world({ none = false } = {}) {
  const thr = (r, L) => (none && r < 140 ? 1e9 : 0) + Math.ceil((Math.asin(36.4 / (2 * r)) * 180 / Math.PI - 4) / 0.1 - 1e-9) + (L === 'certify' && r === 117.5 ? 1 : 0);
  const k = (beta) => Math.round((beta - 4) / 0.1);
  const valid = (d, L) => k(d.beta) >= thr(d.r, L);
  const Q = (r) => 1 - ((r - (none ? 150 : 115)) / 20) ** 2, J = (r) => r / 120;
  const calls = { home: 0, coverage: 0 };
  const res = (d, L) => {
    const s = Math.sqrt(Math.max(Q(d.r), 1e-6) / J(d.r)) * (L === 'screen' ? 1.001 : 1); // Q = J·s² against a unit baseline (Q > 0)
    return { design: d, valid: valid(d, L), complete: true, sMin: s, sMean: s, plateRadius: 140, stiff: { stiffT: J(d.r), stiffR: J(d.r) + 1 } };
  };
  const fake = {
      home: async (d) => { calls.home++; return { home: { violation: k(d.beta) < thr(d.r, 'screen') - 15 ? { cls: 'design' } : null } }; },
      coverage: async (d, L) => { calls.coverage++; return res(d, L); },
      score: async (d, L) => (d.baseline ? { sMin: 1, stiff: { stiffT: 1, stiffR: 2 }, design: d } : res(d, L)),
      worst: async () => ({}),
      rate: (x, b) => { const J = Math.min(x.stiff.stiffT / b.stiff.stiffT, x.stiff.stiffR / b.stiff.stiffR); return { J, Q: J * (x.sMin / b.sMin) ** 2 }; },
  };
  // the certify-only invalid β of r 117.5 stops on a certify-only ray (3); the others on ray 0, which both levels run
  const ev = withRays(fake, res, { fault: (d, L) => (L === 'certify' && d.r === 117.5 && k(d.beta) === thr(117.5, 'screen') ? 3 : 0) });
  return { calls, thr, ev };
}

test('boundary tracking finds the smallest valid β at every r', async () => {
  const w = world(), spec = normalize({ ...SPEC, search: { strategy: 'grid' } }, BUILT);
  const s = makeSearch({ ev: w.ev, spec });
  for (const [i, r] of s.fVals.entries()) assert.equal(await s.boundary(i, 'screen'), w.thr(r, 'screen'), `r ${r}`);
  const perPoint = w.calls.coverage / s.fVals.length;
  assert.ok(perPoint < 4, `${perPoint} coverage evaluations per r once neighbors predict the threshold`);
});

test('golden section + certificate reach the brute-force decision with fewer evaluations', async () => {
  const run = async (strategy) => {
    const w = world(), spec = normalize({ ...SPEC, search: { strategy } }, BUILT);
    const search = makeSearch({ ev: w.ev, spec });
    const out = await decide({ ev: w.ev, search, spec, baseline: { ...BUILT, baseline: true } });
    return { out, calls: w.calls.coverage, thr: w.thr };
  };
  const grid = await run('grid'), gold = await run('fibonacci');
  assert.deepEqual(gold.out.pick.design, grid.out.pick.design);
  assert.equal(gold.out.pick.design.r, 117.5, 'within 2 % of the best Q (r 115) the stiffer r 117.5 wins');
  assert.equal(gold.out.pick.design.beta, +(4 + 0.1 * gold.thr(117.5, 'certify')).toFixed(6), 'its certify threshold (one step above the screen one)');
  assert.ok(gold.calls < grid.calls / 2, `golden ${gold.calls} vs grid ${grid.calls} coverage evaluations`);
  assert.deepEqual(gold.out.boundViolations, []);
});

test('golden section finds the valid interval when both probes have no valid design', async () => {
  const run = async (strategy) => {
    const w = world({ none: true }), spec = normalize({ ...SPEC, search: { strategy } }, BUILT);
    const search = makeSearch({ ev: w.ev, spec });
    return decide({ ev: w.ev, search, spec, baseline: { ...BUILT, baseline: true } });
  };
  const grid = await run('grid'), gold = await run('fibonacci');
  assert.ok(gold.pick.design.r >= 140);
  assert.deepEqual(gold.pick.design, grid.pick.design);
});

// The cache fingerprint must change with every module an evaluation runs:
// the evaluator's and the workers' local imports, transitively.
test('the cache fingerprint covers every module the evaluator imports', () => {
  const ROOT = fileURLToPath(new URL('../', import.meta.url)), seen = new Set(), todo = ['design/method/worker.mjs', 'design/method/evaluator.mjs'];
  while (todo.length) {
    const f = todo.pop();
    if (seen.has(f)) continue;
    seen.add(f);
    const src = readFileSync(join(ROOT, f), 'utf8');
    for (const m of src.matchAll(/(?:from|import)\s+['"](\.[^'"]+)['"]|import\(\s*['"](\.[^'"]+)['"]|new URL\(['"](\.[^'"]+\.m?js)['"]/g)) {
      const p = norm(join(dirname(f), m[1] ?? m[2] ?? m[3]));
      if (existsSync(join(ROOT, p))) todo.push(p);
    }
  }
  assert.deepEqual([...seen].filter((f) => !SOURCES.includes(f) && !KEYS_ONLY.includes(f)).sort(), []);
});
