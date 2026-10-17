// design/method/certify.mjs on synthetic evaluators (no meshes): the bound
// never falls below the certify Q and tightens to it as rays run; a point
// whose certify boundary is one β step above the screen's, with a higher Q
// there, is not dropped on the lower design's bound (premise (2) guard); the
// schedule leaves a stalled β_k+1 for β_k; k's moves and their checks.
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

// One design, six rays: the binding s (ray 3) and the binding stiffness (ray
// 4) on different rays, which the baseline the order is learned from ranks
// last — so the bound tightens step by step.
test('the bound stays above the certify Q and reaches it once every ray ran', async () => {
  const S = [0.9, 0.8, 0.95, 0.6, 1.2, 0.85], K = [1.3, 1.1, 1.2, 1.25, 0.9, 1.4];
  const SB = [0.7, 0.75, 0.8, 1.3, 1.2, 0.72], KB = [1, 1.05, 1.1, 1.5, 1.6, 1.02]; // the baseline's: order 0 5 1 2 4 3
  const dirs = S.map((_, i) => [0, 1, 2, 3, 4, 5].map((k) => (k === i ? 1 : 0)));
  const ray = (i, s = S) => ({ dir: dirs[i], s: s[i], stop: null, stab: [], refined: true });
  const at = (p, k = K) => { const i = p.findIndex((v) => v !== 0); return i < 0 ? 2 : k[i]; }; // home stiffest
  const ev = {
    levels: { screen: { dirs: [] }, certify: { dirs, method: 'root' } }, workers: 1,
    home: async () => ({ home: { violation: null } }),
    ik: async () => S.map((s) => ({ s: s + 0.3 })),
    peek: async () => S.map(() => null),
    rays: async (d, L, idx) => { const out = S.map(() => null); for (const i of idx) out[i] = ray(i); return out; },
    stiffEach: async (d, poses) => poses.map((p) => ({ stiffT: at(p, d.baseline ? KB : K), stiffR: 2 * at(p, d.baseline ? KB : K) })),
    coverage: async () => ({ rays: dirs.map((_, i) => ray(i, SB)) }), // the baseline's (init)
  };
  const spec = normalize(SPEC, BUILT), base = { design: { ...BUILT, baseline: true }, sMin: 1, stiff: { stiffT: 1, stiffR: 2 } };
  const exact = Math.min(...K) * Math.min(...S) ** 2;
  const C = makeCertifier({ ev, spec, base });
  await C.init();
  const p = await C.add('x', { at: () => ({ r: 120 }), k0: 0, K: 1, certify: async () => ({ Q: exact, J: Math.min(...K), k: 0 }) });
  await C.run();
  assert.equal(p.result.Q, exact);
  assert.equal(p.history.length, 4, 'two rays per step (one worker, one open point)');
  for (const [m, b] of p.history.entries()) {
    assert.ok(b >= exact * (1 - 1e-12), `bound ${b} below the certify Q ${exact}`);
    if (m) assert.ok(b < p.history[m - 1], 'tightens with every step');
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
  const ev = withRays(fake, res, { fault: (d, L) => (L === 'certify' && d.r === 120 && k(d.beta) === thrS(120) ? 3 : 0) });
  const spec = normalize(SPEC, BUILT);
  const events = [], log = (e) => events.push(e);
  const out = await decide({ ev, search: makeSearch({ ev, spec, log }), spec, baseline: { ...BUILT, baseline: true }, log });
  assert.deepEqual(events.filter((e) => e.ev === 'certify-shift').map((e) => [e.r, e.from, e.to]), [[120, k(9), k(9.1)]], 'certify events named by value');
  assert.ok(events.filter((e) => e.ev === 'certify-step').every((e) => e.beta === +(4 + 0.1 * e.k).toFixed(6)), 'with their β');
  assert.equal(out.pick.design.r, 120);
  assert.equal(out.pick.design.beta, 9.1, 'certified one step above its screen boundary');
  const row = out.certify.find((r) => r.r === 120);
  assert.deepEqual(row.shifts, [{ from: k(9), to: k(9.1) }]);
  assert.equal(row.rise, 1, 'one step above: premise (2) holds');
  assert.deepEqual(out.boundViolations, []);
  assert.ok(out.certify.length < 5, `${out.certify.length} of 5 points certified`);
});

// Certifier worlds on lattice points: D[id][k] = {home, s, fault, cached,
// screen, ik} (home 'home': its home check fails; s: every certify ray's s,
// or per ray; fault: a ray that stops plate-caused; cached: certify rays
// known before any run; screen: the two screen rays, refined, {s, hi}; ik:
// per ray its IK-only stop). Unit stiffness everywhere and a unit baseline:
// B = s̄².
function cworld(D, { n = 24, workers = 2 } = {}) {
  const dirs = Array.from({ length: n }, (_, i) => [0, 1, 2, 3, 4, 5].map((k) => (k === i % 6 ? (i % 12 < 6 ? 1 : -1) * (1 + Math.floor(i / 12)) : 0)));
  const of = (d) => D[d.id][d.k];
  const ray = (d, i) => ({ dir: dirs[i], s: Array.isArray(of(d).s) ? of(d).s[i] : of(d).s, stab: [], refined: true,
    stop: of(d).fault === i ? { type: 'clearance', cls: 'design' } : null });
  const unit = { stiffT: 1, stiffR: 1 };
  const ev = {
    levels: { screen: { dirs: dirs.slice(0, 2), method: 'root' }, certify: { dirs, method: 'root' } }, workers,
    home: async (d) => ({ home: { violation: !d.baseline && of(d).home === 'home' ? { cls: 'design' } : null } }),
    ik: async (d) => dirs.map((_, i) => ({ s: of(d).ik?.[i] ?? Infinity })),
    peek: async (d, L) => (L === 'screen'
      ? [0, 1].map((i) => (of(d).screen?.[i] ? { dir: dirs[i], stop: { type: 'collision', cls: 'range' }, stab: [], refined: true, ...of(d).screen[i] } : null))
      : dirs.map((_, i) => (of(d).cached?.includes(i) ? ray(d, i) : null))),
    rays: async (d, L, idx) => { const out = dirs.map(() => null); for (const i of idx) out[i] = ray(d, i); return out; },
    stiffEach: async (d, poses) => poses.map(() => unit),
    coverage: async () => ({ rays: dirs.map((dir, i) => ({ dir, s: 1 + 0.01 * i, stop: null })) }), // the baseline: order 0, 1, …
  };
  const events = [], calls = [];
  const C = makeCertifier({ ev, spec: normalize(SPEC, BUILT), base: { design: { baseline: true }, sMin: 1, stiff: unit }, log: (e) => events.push(e) });
  // a point: certify(k) as boundary tracking would find it, at kC (Q = s_min², J 1; kC null: no valid β)
  const add = (id, k0, kC = k0) => C.add(id, { at: (k) => ({ id, k }), k0, K: D[id].length, certify: async (k) => {
    calls.push([id, k]);
    return kC === null ? null : { Q: Math.min(...[D[id][kC].s].flat()) ** 2, J: 1, k: kC };
  } });
  return { C, events, calls, add };
}

test('a β_k+1 whose bound stalls in the band leaves the point to β_k', async () => {
  const w = cworld({
    a: [{ home: 'home', s: 1 }, { s: 1 }, { s: 1.2 }], // certified first: Q 1, the band from 0.98
    b: [{ home: 'home', s: 1 }, { s: [0.9, ...new Array(23).fill(1)] }, { s: 0.995 }], // Q 0.81 at β_k, 0.990 at β_k+1
  });
  await w.add('a', 1);
  await w.C.run();
  const b = await w.add('b', 1);
  await w.C.run();
  assert.equal(b.result.Q, 0.81);
  assert.equal(b.k, 1, 'β_k valid: no rise');
  const on = w.events.filter((e) => e.ev === 'certify-step' && e.id === 'b').map((e) => e.on);
  assert.deepEqual(on.slice(0, 3), [1, 2, 2], 'β_k until its bound leaves the band, β_k+1 until a step leaves its bound unchanged');
  assert.ok(on.slice(3).every((k) => k === 1), 'then β_k to its end');
  assert.deepEqual(w.events.filter((e) => e.ev === 'certify-stall').map((e) => [e.id, e.k]), [['b', 2]], 'logged');
  assert.equal(b.rays, 24 + 8, 'four rays per step: 24 of β_k and 8 of β_k+1');
});

test('k moves: a stop at β_k+1 is reported, a dead β is nonmonotone, a stop at add is a proof; no proof, no valid β', async () => {
  const w = cworld({
    a: [{ home: 'home', s: 1 }, { s: 1 }, { s: 1.2 }],
    c: [{ home: 'home', s: 1 }, { s: [0.9, ...new Array(23).fill(1)] }, { s: 1, fault: 0 }, { s: 1 }], // β_k+1 stops: k + 2
    d: [{ home: 'home', s: 1 }, { s: 1 }, { home: 'home', s: 1 }], // β_k+1 dead
    e: [{ s: 1 }, { s: 1, fault: 5, cached: [5] }, { s: 1 }], // no proof for β_k-1, a cached stop at β_k
    g: [{ s: 1 }, { s: 1 }], // no proof for β_k-1
    h: [{ home: 'home', s: 1 }, { s: 1, fault: 2, cached: [2] }], // a stop at the top of the lattice
    m: [{ home: 'home', s: 1 }, { s: 1, fault: 5, cached: [5] }, { home: 'home', s: 1 }, { s: 1 }], // a stop, then a dead β as β_k
    x: [{ home: 'home', s: 1 }, { s: [0.9, ...new Array(23).fill(1)] }, { s: 1, fault: 0 }, { s: 0.5 }], // k + 2, then below the band
    n: [{ home: 'home', s: 1 }, { s: 1 }, { s: 1 }], // tracking finds no valid β
    z: [{ home: 'home', s: 1 }, { s: 1, fault: 5, cached: [5] }, { s: 1, fault: 5, cached: [5] }], // stops up to the top
    dn: [{ home: 'home', s: 1 }, { s: 1 }, { home: 'home', s: 1 }], // β_k+1 dead, and tracking finds no valid β
  });
  await w.add('a', 1);
  await w.C.run();
  const [c, d, e, g, h] = [await w.add('c', 1, 3), await w.add('d', 1), await w.add('e', 1, 2), await w.add('g', 1), await w.add('h', 1)];
  const [m, x, nn] = [await w.add('m', 1, 3), await w.add('x', 1, 3), await w.add('n', 1, null)];
  await w.add('z', 1);
  const dn = await w.add('dn', 1, null);
  assert.deepEqual(m.shifts, [{ from: 1, to: 2 }, { from: 2, to: 3 }], 'the dead β is invalid all the same');
  assert.equal(w.C.bound('g'), Infinity, 'β_k-1 not shown invalid: certified by boundary tracking');
  assert.equal(h.Q, -Infinity);
  assert.ok(w.C.summary(h).none, 'no valid β left');
  assert.ok(w.events.some((x) => x.ev === 'certified' && x.id === 'h' && x.Q === null), 'logged');
  assert.equal(e.proof, 'shift');
  assert.equal(e.k, 2);
  assert.ok(Number.isFinite(w.C.bound('e')), 'the stop proves β_k-1 invalid: e is bounded');
  assert.equal(w.C.bound('d'), Infinity, 'nonmonotone: certified by boundary tracking');
  assert.deepEqual(w.events.filter((ev) => ev.ev === 'nonmonotone').map((ev) => [ev.id, ev.k, !!ev.tracked]),
    [['d', 2, true], ['m', 2, false], ['dn', 2, true]], 'tracked: B* went to ∞ (plot_method.py skips the point)');
  await w.C.run();
  assert.deepEqual(d.shifts, []);
  assert.equal(d.rays, 0, 'no ray before tracking');
  assert.deepEqual(w.calls.find(([id]) => id === 'd'), ['d', 1]);
  assert.deepEqual([g.rays, w.calls.find(([id]) => id === 'g')], [0, ['g', 1]]);
  assert.ok(!w.calls.some(([id]) => id === 'h'));
  assert.deepEqual(c.shifts, [{ from: 1, to: 3 }]);
  assert.ok(nn.result === null && w.C.summary(nn).none, 'no valid β');
  assert.ok(w.events.some((ev) => ev.ev === 'certified' && ev.id === 'n' && ev.Q === null), 'logged');
  assert.ok(!x.result && w.C.bound('x') < 0.98, 'x: dropped at β_k+2');
  assert.deepEqual(w.C.violations().map((v) => [v.id, v.k, v.rise, v.certified, v.proof]),
    [['c', 3, 2, true, 'home'], ['m', 3, 2, true, 'home'], ['x', 3, 2, false, 'home'], ['z', 3, 2, false, 'home']],
    'two steps above the screen boundary, certified or not: premise (2) broken');
  const vx = w.C.violations().find((v) => v.id === 'x'), vz = w.C.violations().find((v) => v.id === 'z');
  assert.ok(vx.Q === null && !vx.none && Number.isFinite(vx.ub), 'not certified: no Q, a finite bound');
  assert.ok(vz.none && vz.ub === -Infinity, 'stops past the lattice: -∞, only with none');
  const sdn = w.C.summary(dn);
  assert.ok(sdn.none && sdn.ub === Infinity && sdn.ub0 === Infinity, 'sent to tracking, which found no β: +∞ with none');
  assert.ok(w.events.filter((ev) => ev.ev === 'certified' && ev.Q === null).every((ev) => !('k' in ev)), 'no β on a no-β event');
});

// Before any certify ray: a refined screen ray caps its certify s at hi, an
// empty bisection (s_S > hi) at s_S itself, the IK-only stop at its s + TOL.
test('caps: the screen ray\'s hi, or its s when its bisection was empty, and the IK stop + TOL', async () => {
  const at = (s, i) => Object.assign(new Array(24).fill(1), { [i]: s });
  const w = cworld({
    hi: [{ home: 'home', s: 1 }, { s: at(0.505, 0), screen: [{ s: 0.5, hi: 0.51 }] }, { s: 1 }],
    empty: [{ home: 'home', s: 1 }, { s: at(0.45, 1), screen: [null, { s: 0.45, hi: 0.44 }] }, { s: 1 }],
    ik: [{ home: 'home', s: 1 }, { s: at(0.55, 2), ik: at(0.55, 2) }, { s: 1 }],
    nohi: [{ home: 'home', s: 1 }, { s: 1, screen: [{ s: 0.5 }] }, { s: 1 }],
    unref: [{ home: 'home', s: 1 }, { s: 1, screen: [{ s: 0.5, refined: false }] }, { s: 1 }], // the evaluator reuses these
  });
  for (const [id, cap, q] of [['hi', 0.51, 0.505], ['empty', 0.45, 0.45], ['ik', 0.55 + 1e-6, 0.55]]) {
    await w.add(id, 1);
    const B = w.events.find((e) => e.ev === 'certify-add' && e.id === id).B;
    assert.equal(B, cap ** 2, id);
    assert.ok(B >= q ** 2, `${id}: the bound ${B} below the certify Q ${q ** 2}`);
  }
  await assert.rejects(w.add('nohi', 1), /without hi/, 'a refined root screen ray needs its hi');
  await assert.rejects(w.add('unref', 1), /not reused/, 'an unrefined one is the certify ray: reused, never capped');
});

// The synthetic world refuses settings that break its own premises.
test('fake_rays: a world that breaks its premises throws', async () => {
  const stiff = { stiffT: 1, stiffR: 1 };
  const world = (screen, certify, fault) => withRays({ levels: {} }, (d, L) => ({ stiff, ...(L === 'screen' ? screen : certify) }), { fault });
  const bad = [
    [{ valid: true, sMin: 1 }, { valid: true, sMin: 1.1 }, () => 0, /certify s_min 1.1 not at most/],
    [{ valid: false, sMin: 1 }, { valid: true, sMin: 1 }, () => 0, /the screen rejects is valid/],
    [{ valid: false, sMin: 1 }, { valid: false, sMin: 1 }, (d, L) => (L === 'screen' ? 3 : 0), /screen stop ray 3/],
    [{ valid: true, sMin: 1 }, { valid: false, sMin: 1 }, () => 1, /stop ray 1: a certify-only one/],
  ];
  for (const [screen, certify, fault, re] of bad) await assert.rejects(world(screen, certify, fault).rays({}, 'certify', [2]), re);
  await world({ valid: true, sMin: 1 }, { valid: false, sMin: 0.9 }, () => 2).rays({}, 'certify', [2]); // a sound one runs
});
