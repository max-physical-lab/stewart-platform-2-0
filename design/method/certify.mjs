// The certificate (decide.mjs, funnel.mjs stage 3): which screened points to
// certify, and how many certify rays each needs before it can be dropped.
//
// Bound of a design D (one β) at the certify level, after any subset R of its
// certify rays has run:
//   Q_C(D) <= B(D) = min(Kt(P)/Kt_b, Kr(P)/Kr_b) · (s̄/s_min,b)²
//   P   poses known to be among D's certify reach poses: home; both poses of
//       every ray of R; of every screen ray of D the certify level reproduces
//       (unrefined: the same at every refine, rays.mjs); and of every other
//       screen ray with s_S >= 1 (its certify s is >= s_S, and the reach
//       poses clamp s at 1: fullmodel.mjs reachPoses)
//   s̄   min over D's certify rays of: s (R and the reproduced rays: exact);
//       the other screen rays' max(hi, s_S) (the certify bisection continues
//       the screen's halvings below hi; an empty one, s_S > hi, gives s_S at
//       every refine: rays.mjs; walk rays: s_S + STEP/2^refine_S); the
//       IK-only stop + TOL (root method); S_MAX
// Proof: Kt_C, Kr_C are minima over D's certify reach poses and P is a subset
// (a pose's stiffness does not depend on the other poses: stiffnessEach);
// each term of s̄ is >= its ray's certify s (rays.mjs). Premises: the code's
// determinism, given the screen's seed, method and verify and a refine at
// least the screen's (spec.mjs enforces them), with a design's checks (the
// violation at each sampled pose, the IK root) the same at both levels; and
// every design sharing D's cache key agrees with D on those checks, and on
// stiffness within violations()' 1e-9. The key (designKey: each parameter
// rounded to 6 decimals) names the home, ray, ik and stiffEach entries, and
// each is written by whichever such design ran it first (studies share the
// cache): docs/mechanics.md §7.4.
//
// Point x. Its certify Q is its certify boundary design's, β_C(x). With k the
// lowest β index not shown invalid at the certify level (first the screen
// boundary), x is bounded by
//   B*(x) = max(B(β_k), B(β_k+1))   while β_k is not shown valid,
//         = Q_C(β_k)                once all its rays ran with no plate-caused stop;
// β_k-1 is shown invalid at the certify level first (the home check, or a
// certify ray in a direction where the screen stopped plate-caused there). A
// plate-caused stop at β_k (or β_k+1: validity is monotone in β, the boundary
// premise) moves k up. Premise (2): β_C(x) <= β_k+1. Q_C(β_k+1) can exceed
// Q_C(β_k) (plate-e5 r117.5: 0.980 at 8.9, 0.971 at 8.8), so B(β_k) alone is
// no bound of x. Checked (violations(), decide.mjs boundViolations): rise =
// k − the screen boundary (in steps) must be <= 1 on every point, certified
// or not — else dropping it at its screen boundary would have broken (2) —
// and no B* a certified point had (`history`) may be below its certified Q.
// A dead β_k+1 (home invalid or infeasible) above a β_k not shown invalid
// breaks the monotone premise: logged nonmonotone, and the point is certified
// by boundary tracking (B* = ∞), as one with no proof for β_k-1.
//
// Schedule: the open points (B* >= (1 - tie)·best certified Q) by B*, the two
// highest each step, 2·workers certify rays between them: of β_k while
// B(β_k) reaches the band (towards its validity), else of β_k+1 — until a
// step on β_k+1 leaves its bound where it was (it is likely at its certify Q,
// in the band); then of β_k, which ends the point either way (a stop moves k;
// valid, its Q is below the band). Rays run in the order learned from every
// fully run certify design (the baseline first): the directions that held the
// lowest s/s_min and the lowest j/J of a design, interleaved (j: a ray's
// poses' stiffness ratio).
import { S_MAX, STEP, TOL } from './rays.mjs';

const HOME = [0, 0, 0, 0, 0, 0];
const r9 = (d) => d.map((x) => +x.toFixed(9)).join();
const isFault = (ray) => ray?.stop?.cls === 'design';

// ev: evaluator (rays, peek, ik, home, stiffEach, coverage, levels, workers);
// base: the certify baseline's score.
export function makeCertifier({ ev, spec, base, log = () => {} }) {
  const lv = ev.levels.certify, n = lv.dirs.length, half = spec.task.half, tie = spec.decision.tie;
  const root = lv.method === 'root', ds = (STEP / 2 ** spec.fidelity.screen.refine) * (1 + 1e-9);
  const cIndex = new Map(lv.dirs.map((d, i) => [r9(d), i]));
  const step = Math.max(1, ev.workers ?? 1);
  const jOf = (st) => (st ? Math.min(st.stiffT / base.stiff.stiffT, st.stiffR / base.stiff.stiffR) : Infinity);
  const posesOf = (ray, s = ray.s) => [0.5, 1].map((t) => ray.dir.map((v, k) => v * t * Math.min(s, 1) * half[k]));

  // order: per direction the lowest s/s_min and j/J over the fully run designs
  const HS = new Array(n).fill(Infinity), HJ = new Array(n).fill(Infinity);
  let order = [...Array(n).keys()];
  function learn(s, j) { // s[i], j[i] of a fully run design
    const sm = Math.min(...s), jm = Math.min(...j);
    for (let i = 0; i < n; i++) { HS[i] = Math.min(HS[i], s[i] / sm); HJ[i] = Math.min(HJ[i], j[i] / jm); }
    const byS = [...order].sort((a, b) => HS[a] - HS[b] || a - b), byJ = [...order].sort((a, b) => HJ[a] - HJ[b] || a - b);
    const seen = new Set();
    order = [];
    for (let m = 0; m < n; m++) for (const i of [byS[m], byJ[m]]) if (!seen.has(i)) { seen.add(i); order.push(i); }
  }

  // Bound state of one design at the certify level.
  async function design(d) {
    // cap: S_MAX (+1e-9: the walk's summed 0.1 steps can end a hair above it)
    const st = { design: d, s: new Array(n).fill(null), j: new Array(n).fill(null), cap: new Array(n).fill(S_MAX + 1e-9),
      t: Infinity, r: Infinity, done: 0, fault: false, dead: null };
    const h = await ev.home(d);
    if (h.infeasible || h.home.violation) { st.dead = h.infeasible ? 'infeasible' : 'home'; st.fault = true; return st; } // invalid (boundary.mjs)
    const [ik, cert, scr, home] = await Promise.all([root ? ev.ik(d, 'certify') : null, ev.peek(d, 'certify'),
      ev.peek(d, 'screen'), ev.stiffEach(d, [HOME])]);
    absorbStiff(st, home);
    if (ik) ik.forEach((x, i) => { st.cap[i] = Math.min(st.cap[i], x.s + TOL); });
    const extra = [];
    scr.forEach((ray) => {
      const i = ray ? cIndex.get(r9(ray.dir)) : undefined;
      if (i === undefined || cert[i]) return;
      st.cap[i] = Math.min(st.cap[i], capOf(ray));
      if (ray.s >= 1) extra.push(...posesOf(ray, 1));
    });
    if (extra.length) absorbStiff(st, await ev.stiffEach(d, extra));
    await absorb(st, cert.flatMap((ray, i) => (ray ? [i] : [])), cert);
    return st;
  }
  // a screen ray's certify s is at most this (header)
  function capOf(ray) {
    if (!root) return ray.s + ds;
    if (ray.refined === false) throw new Error(`certify: unrefined screen ray not reused (dir ${ray.dir}): level settings differ?`);
    if (ray.hi === undefined) throw new Error(`certify: refined root screen ray without hi (dir ${ray.dir})`);
    return Math.max(ray.hi, ray.s);
  }
  function absorbStiff(st, each) {
    for (const x of each) if (x) { st.t = Math.min(st.t, x.stiffT); st.r = Math.min(st.r, x.stiffR); }
  }
  async function absorb(st, idx, rays) {
    if (!idx.length) return;
    const each = await ev.stiffEach(st.design, idx.flatMap((i) => posesOf(rays[i])));
    idx.forEach((i, m) => {
      st.s[i] = rays[i].s; st.done++;
      st.fault ||= isFault(rays[i]);
      st.j[i] = Math.min(jOf(each[2 * m]), jOf(each[2 * m + 1]));
    });
    absorbStiff(st, each);
  }
  const bound = (st) => {
    if (!st || st.fault) return -Infinity; // none or invalid: not the boundary
    let s = Infinity;
    for (let i = 0; i < n; i++) s = Math.min(s, st.s[i] ?? st.cap[i]);
    return Math.min(st.t / base.stiff.stiffT, st.r / base.stiff.stiffR) * (s / base.sMin) ** 2;
  };
  async function advance(st, size) {
    const idx = order.filter((i) => st.s[i] === null).slice(0, size);
    const rays = await ev.rays(st.design, 'certify', idx);
    await absorb(st, idx, rays);
    if (st.done === n && !st.fault) learn(st.s, st.j);
    return idx.length;
  }

  // Baseline profile: the first ray order.
  async function init() {
    const cov = await ev.coverage(base.design, 'certify'), each = await ev.stiffEach(base.design, cov.rays.flatMap((r) => posesOf(r)));
    learn(cov.rays.map((r) => r.s), cov.rays.map((_, i) => Math.min(jOf(each[2 * i]), jOf(each[2 * i + 1]))));
  }

  // Point: at(k) its design at β index k, k0 its screen boundary index, K
  // the lattice size, certify(k) -> its certify-level result (boundary
  // tracking from k; once β_k ran fully, its rays are cached).
  const points = new Map();
  async function add(id, { at, k0, K, certify }) {
    const p = { id, at, K, certify, k0, k: k0, cur: null, nxt: null, proof: null, Q: null, history: [], shifts: [], result: null,
      rays: 0, stalled: false };
    points.set(id, p);
    p.proof = await prove(p, k0 - 1);
    await place(p, k0);
    await settle(p);
    if (!p.proof && p.shifts.length) p.proof = 'shift'; // a stop at the screen boundary: β_k-1 is invalid
    p.history.push(bstar(p));
    log({ ev: 'certify-add', id, k: p.k, proof: p.proof, bound: bstar(p), B: bound(p.cur), Bnext: bound(p.nxt) });
    if (!p.cur) log({ ev: 'certified', id, Q: null, rays: 0 }); // no valid β (no k: it would read as a β)
    return p;
  }
  // β_k-1 invalid at the certify level: its home check, or a screen
  // plate-caused direction rerun at the certify level.
  async function prove(p, k) {
    if (k < 0) return 'floor';
    const d = p.at(k), h = await ev.home(d);
    if (h.infeasible || h.home.violation) return 'home';
    for (const ray of (await ev.peek(d, 'screen')).filter(isFault)) {
      const i = cIndex.get(r9(ray.dir));
      if (i !== undefined && isFault((await ev.rays(d, 'certify', [i]))[i])) return 'ray';
    }
    return null;
  }
  async function place(p, k) {
    p.k = k;
    [p.cur, p.nxt] = await Promise.all([k < p.K ? design(p.at(k)) : null, k + 1 < p.K ? design(p.at(k + 1)) : null]);
  }
  const bstar = (p) => {
    if (p.Q !== null) return p.Q;
    if (!p.proof || p.nxt?.dead) return Infinity; // β_k-1 not shown invalid, or nonmonotone: certify it
    return Math.max(bound(p.cur), bound(p.nxt));
  };
  const valid = (st) => st && st.done === n && !st.fault;

  // A plate-caused stop at β_k moves k up by one; at β_k+1 by two (it shows
  // β_k invalid too: validity is monotone in β). A dead β_k+1 is no stop (the
  // home check holds at every level, so β_k0's screen validity contradicts
  // it): nonmonotone. A dead β reached as β_k (k moved past a stop) is
  // invalid all the same, and logged nonmonotone too. Past the lattice: no
  // valid β.
  async function settle(p) {
    for (;;) {
      if (p.cur?.dead) log({ ev: 'nonmonotone', level: 'certify', id: p.id, k: p.k, dead: p.cur.dead });
      if (p.cur && !p.cur.fault && p.nxt?.dead) {
        log({ ev: 'nonmonotone', level: 'certify', id: p.id, k: p.k + 1, dead: p.nxt.dead, tracked: true }); // B* = ∞
        break;
      }
      if (!p.cur || !(p.cur.fault || p.nxt?.fault)) break;
      const to = p.k + (p.nxt?.fault && !p.cur.fault ? 2 : 1);
      p.shifts.push({ from: p.k, to });
      log({ ev: 'certify-shift', id: p.id, from: p.k, to });
      if (to === p.k + 1) { p.cur = p.nxt; p.k = to; p.nxt = to + 1 < p.K ? await design(p.at(to + 1)) : null; } else await place(p, to);
    }
    if (!p.cur) p.Q = -Infinity;
  }

  // One step of point id against the band threshold thr, `size` rays. ->
  // 'certified' | 'none' (no valid β left) | 'step'.
  async function stepPoint(id, thr, size) {
    const p = points.get(id);
    if (bstar(p) === Infinity || valid(p.cur)) { // certify (tracking at the certify level resolves an unproven β_k-1)
      p.result = await p.certify(p.k);
      p.Q = p.result ? p.result.Q : -Infinity;
      if (p.result?.k !== undefined) p.k = p.result.k;
      return p.result ? 'certified' : 'none';
    }
    // β_k while it reaches the band (or β_k+1 is gone, fully run or stalled), else β_k+1
    const st = bound(p.cur) >= thr || !p.nxt || p.nxt.done === n || p.stalled ? p.cur : p.nxt;
    const k = p.k, on = k + (st === p.cur ? 0 : 1), was = bound(p.nxt); // before settle moves k
    p.rays += await advance(st, size);
    await settle(p);
    if (p.k !== k) p.stalled = false;
    else if (st === p.nxt && !(bound(p.nxt) < was)) {
      p.stalled = true;
      log({ ev: 'certify-stall', id, k: k + 1, B: bound(p.nxt) });
    }
    p.history.push(bstar(p));
    log({ ev: 'certify-step', id, k: p.k, rays: p.rays, on, B: bound(p.cur), Bnext: bound(p.nxt) });
    return p.cur ? 'step' : 'none';
  }

  // Certify best-first until no open point remains; best: the best certified Q
  // so far (a point added later reopens the loop through run()).
  let best = -Infinity;
  async function run() {
    for (;;) {
      const thr = (1 - tie) * best;
      const open = [...points.values()].filter((p) => p.Q === null && bstar(p) >= thr && bstar(p) > -Infinity)
        .sort((a, b) => bstar(b) - bstar(a));
      if (!open.length) return;
      const now = open.slice(0, 2), size = Math.ceil((2 * step) / now.length);
      await Promise.all(now.map(async (p) => {
        const r = await stepPoint(p.id, thr, size);
        if (r === 'certified') {
          best = Math.max(best, p.Q);
          log({ ev: 'certified', id: p.id, k: p.k, Q: p.Q, J: p.result.J, ub: Math.min(...p.history), rays: p.rays });
        } else if (r === 'none') log({ ev: 'certified', id: p.id, Q: null, rays: p.rays }); // no valid β: tracking found none, or stops moved k past the lattice (no k, as in add)
      }));
    }
  }

  // rise: k - k0, the certify boundary's for a certified point, else the current k's
  const summary = (p) => ({ id: p.id, k: p.k, rise: p.k - p.k0, bound: bstar(p), ub: Math.min(...p.history),
    ub0: p.history[0], proof: p.proof, shifts: p.shifts, rays: p.rays, certified: !!p.result, none: p.Q === -Infinity });
  // premise (2) broken: a point (certified or not) whose k rose more than one
  // step, or a certified Q above a bound the point had. ub is +∞ when every B*
  // the point had was (sent to boundary tracking), −∞ only with none (stops
  // moved k past the lattice); run.mjs writes infinities as strings
  const violations = () => [...points.values()].filter((p) => p.k - p.k0 > 1 || (p.result && p.result.Q > Math.min(...p.history) * (1 + 1e-9)))
    .map((p) => ({ id: p.id, k: p.k, Q: p.result?.Q ?? null, ub: Math.min(...p.history), rise: p.k - p.k0, proof: p.proof,
      certified: !!p.result, none: p.Q === -Infinity }));
  return { init, add, run, points, summary, violations, bound: (id) => bstar(points.get(id)), best: () => best };
}
