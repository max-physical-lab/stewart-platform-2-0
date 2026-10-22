"""The oracle: the best a controller could do on a level, knowing F(t) in advance, with no latency or noise.

Per level one linear program (HiGHS) on a grid of DT: maximize the margin m = the ball's closest approach to the
plate's rim, min_t (R − |x(t)|), over the plate's motion, subject to the physics and the machine's authority.
In the plate frame a ball rolling without slip (I = k·m·r²) on a plate tilted by the normal n (|n| = sin θ) and
translating with acceleration a_p obeys (m(1+k)·ẍ = −m·g_eff·n − m·a_p + F, the friction f = −k·m·ẍ):
    ẍ = (−g_eff·n − a_p)/(1 + k) + a_d,    g_eff = g − F_z/m,    a_d = F_h/(m(1+k))   (rl/disturb.py's units)
- tilt: n integrates its rate w, |w| ≤ W, |Δw| ≤ Ẇ·DT, |n| ≤ sin(cap), each per axis (x, y) (n_x tilts about
  pitch, n_y about roll: the action box's per axis);
- translation: p, ṗ, a_p, |p| ≤ P, |ṗ| ≤ V, |a_p| ≤ A per axis (the region's box and the drives' limits);
- an impulse Δv at the ball's centre (the env's: m·Δv over one substep, rl/forcing.py) makes it slide, and friction
  turns it into rolling at Δv/(1 + k) (the angular momentum about the contact point): the plan sees Δv/(1 + k)
  horizontally from the step it lands (the short slip in between left out; in the air, no contact to roll on: the
  whole Δv until it lands, then Δv/(1 + k)); a vertical Δv is a hop, which spans the causal pieces it outlasts;
- no slip: |ẍ| ≤ μ·g_eff/k (a 16-gon around it), soft: a slack costed SLIP mm of margin per mm/s² (a push the
  plate cannot cancel within friction makes the ball slide: physics, not infeasibility); g_eff ≤ 0 or an upward kick is a hop (2Δv_z/g): the plate has no
  hold on the ball then (its horizontal motion is a_d·(1+k) alone);
- the tie-break (causal pieces): the margin's optimum is not unique (m is a minimum over time: past its instant
  the plan is free, and many tilt/translation mixes give one ball acceleration), and a piece's plan at its end is
  the next piece's start, so mc depended on the solver (one level: −220.8 mm simplex, −54.4 interior point). A
  piece's LP adds EPS·Σ w·|z| over what the label reads: the ball's path to the handover b (the piece's realized
  margin) and the whole state handed over (x, v, n, p, q at b, w at b − 1), weights HANDOVER, each × a fixed jitter
  in [1, 1.5) (equal weights let x and y, or two steps, trade exactly and the tie survives), every cost above
  HiGHS's dual tolerance (one below it is never optimized). Of the margin-optimal plans: the one nearest rest (the
  most room for the next, unknown event; the task reward's aim). The cost: the piece's objective (−m + SLIP·slip)
  moves by at most `shift_bound` (≤ 0.40 mm for a 10 s piece at R 140, m ≥ 0); simplex and interior point agree
  on feasible levels to ~2e-3 mm (tests/test_rl_oracle.py), not exactly, and on an infeasible one by a few mm
  (−121.9 vs −124.2: docs/rl.md). The clairvoyant m has no chain and no tie-break;
- the rim: a 32-gon around the disc |x| ≤ R − m (circumscribed: m optimistic by R·(1/cos π/32 − 1) ≤ 0.7 mm).
The polygons around the disc and the no-slip disc, and the per-axis boxes of rate and acceleration make the
authority optimistic (rl/bank.py authority: every bound the most favourable the machine and its DR allow). One
exception: slip is costed SLIP mm of margin per mm/s², so where the plan slips the reported m is below the
free-slip optimum (slip is physics, not a free move). The plate's own heave (z authority) is left out: a stated
deviation (docs/rl.md).
m < 0: infeasible (no plate motion keeps the ball on). Units: mm, s; n unitless.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

from .hop import flights as hop_flights

G = 9806.65  # mm/s²
DT = 0.02  # s: the oracle's grid (the levels are averaged onto it from rl/disturb.py `series`)
K_DISC, K_SET = 32, 16
METHOD = "highs"  # scipy linprog's HiGHS method (docs/rl.md: the A/B)
TIME_LIMIT = 60.0  # s per LP (a piece solves in well under 1 s): past it the simplex is cycling (2026-10-22: one 10k-bank level
#   ran 2.4 h in HiGHS's dual simplex pricing); the LP is then solved by FALLBACK (the label: the tie-break makes it unique)
FALLBACK = "highs-ipm"  # interior point (+ crossover): no simplex pivoting to cycle in
EPS = 1e-6  # per mm·step: the tie-break toward rest (docstring); 0 turns it off
# the handover state's weights (state, step offset from b, weight): each term costs ≥ ~1e-5 per unit, well above
# HiGHS's 1e-7 dual tolerance (a cost below it is never optimized: the tie stays the solver's)
HANDOVER = (("x", 0, 100.0), ("v", 0, 10.0), ("p", 0, 100.0), ("q", 0, 10.0), ("n", 0, 1e4), ("w", -1, 1e4 * DT))
SLIP = 1.0  # mm of margin per mm/s² of slip: the ball slides only where nothing else keeps it held


@dataclass(frozen=True)
class Authority:
    cap: tuple[float, float]  # deg: the tilt the action box allows about home, per axis (x: pitch, y: roll)
    W: tuple[float, float]  # 1/s: |ṅ| per axis
    Wdot: tuple[float, float]  # 1/s²
    P: tuple[float, float]  # mm: translation per axis (x, y)
    V: tuple[float, float]  # mm/s
    A: tuple[float, float]  # mm/s²

    @classmethod
    def iso(cls, cap: float, W: float, Wdot: float, P: float, V: float, A: float) -> Authority:
        """The same bound on both axes."""
        return cls((cap, cap), (W, W), (Wdot, Wdot), (P, P), (V, V), (A, A))


@dataclass(frozen=True)
class Ball:
    k: float = 0.4
    mu: float = 0.4
    R: float = 140.0  # mm: the plate's radius (where the ball leaves it)
    e: float = 0.8  # restitution on the plate (balance/ball.py): a hop is a train of bounces τ0·(1 + e + e² …)


def _ties(b: int) -> list[tuple[str, int, int, float]]:
    """(state, axis, step, weight) the tie-break pulls to rest when the plan is kept to step b (a causal piece's
    handover): the ball's path 1..b (the piece's realized margin) and the whole state at b (the next piece's start;
    the tilt rate w at b − 1, as handed over), weights HANDOVER."""
    out = [("x", j, t, 1.0) for j in range(2) for t in range(1, b + 1)]
    for name, t, w in HANDOVER:
        out += [(name, j, b + t, w) for j in range(2)]
    return out


def _jitter(n: int) -> np.ndarray:
    """Fixed weights in [1, 1.5): generic, so no direction along the optimal face keeps the L1 constant (equal
    weights let x and y, or two steps, trade off exactly: ties the solver then breaks its own way)."""
    return 1.0 + 0.5 * np.random.default_rng(0).random(n)


def shift_bound(b: int, R: float, m: float, au: Authority, v_max: float = 5000.0) -> float:
    """mm: how far the tie-break can move the objective (−m + SLIP·slip) for a handover at step b (docstring): its
    largest value at an untie-broken optimum (×1.5, the jitter's top): the path's |x|₁ ≤ √2·(R − m) at each of b
    steps, the handover state at its bounds (the ball's speed at v_max mm/s)."""
    top = {"x": np.sqrt(2) * (R - min(m, 0.0)), "v": 2 * v_max, "p": sum(au.P), "q": sum(au.V),
           "n": float(np.sin(np.radians(au.cap)).sum()), "w": sum(au.W)}
    return 1.5 * EPS * (b * top["x"] + sum(w * top[name] for name, _, w in HANDOVER))


def grid(acc: np.ndarray, kick: np.ndarray, rate: float, dt: float = DT):
    """(steps, 3) forcing and kicks of one level from its canonical series (rate Hz) onto the oracle's grid."""
    per = int(round(dt * rate))
    T = acc.shape[0] // per
    return acc[: T * per].reshape(T, per, 3).mean(1), kick[: T * per].reshape(T, per, 3).sum(1)


def flights(kick: np.ndarray, ball: Ball, dt: float = DT, other: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """rl/hop.py flights with this ball and gravity."""
    return hop_flights(kick, ball.k, ball.e, dt, G, other)


def solve(acc: np.ndarray, kick: np.ndarray, x0, v0, au: Authority, ball: Ball, dt: float = DT, init: dict | None = None,
          handover: int | None = None, air: np.ndarray | None = None, land: np.ndarray | None = None):
    """Margin m (mm) and the plan for one level on the oracle grid: acc (T, 3) mm/s², kick (T, 3) mm/s; init: the
    plate's state to start from ({n, p, q, w} (2,) each; default level and still, w the rate before step 0); air (T,)
    the steps still in the air from kicks before step 0, land (T, 2) mm/s their landings' share (rl/oracle.py causal: a
    hop spans its pieces)."""
    T = len(acc)
    init = init or {k: np.zeros(2) for k in ("n", "p", "q", "w")}
    lim = {"n": np.sin(np.radians(au.cap)), "p": np.asarray(au.P), "q": np.asarray(au.V), "w": np.asarray(au.W)}
    init = {k: np.clip(v, -lim[k], lim[k]) for k, v in init.items()}  # a piece's start from the last's end: within the
    #   bounds the solver met only to its tolerance
    geff = G - acc[:, 2]
    other = (geff <= 0) | (np.zeros(T, bool) if air is None else air)
    flying, conv = flights(kick, ball, dt, other)
    hop = other | flying  # an upward kick: in the air
    c = (~hop).astype(float)  # the plate's hold on the ball
    ad = np.where(hop[:, None], acc[:, :2] * (1 + ball.k), acc[:, :2])
    # the rolling share of a kick at the centre (docstring); in the air there is no contact to roll on: the whole Δv
    kh = np.where(hop[:, None], kick[:, :2], kick[:, :2] / (1 + ball.k)) + conv
    kick = np.c_[kh + (0.0 if land is None else land), kick[:, 2:]]
    # variables: per axis j: x, v, n, p, q (T+1 each), w, a (T each); then m
    nS, nU = T + 1, T
    off = {}
    pos = 0
    for name, ln in (("x", nS), ("v", nS), ("n", nS), ("p", nS), ("q", nS), ("w", nU), ("a", nU)):
        off[name] = pos
        pos += 2 * ln
    im = pos
    isl = pos + 1  # per step: the no-slip constraint's slack (mm/s²), costed SLIP per unit in the objective
    iu = pos + 1 + T  # one u ≥ |state| per tie-broken (state, axis, step): the tie-break's L1 (docstring)
    tie = _ties(handover) if EPS and handover is not None else []
    nv = iu + len(tie)

    def ix(name, t, j):
        ln = nU if name in ("w", "a") else nS
        return off[name] + j * ln + t

    rows, cols, vals, beq, r = [], [], [], [], 0

    def eq(terms, rhs):
        nonlocal r
        for col, v in terms:
            rows.append(r)
            cols.append(col)
            vals.append(v)
        beq.append(rhs)
        r += 1

    h = dt * dt / 2
    for j in range(2):
        for t in range(T):
            g1 = c[t] * geff[t] / (1 + ball.k)
            a1 = c[t] / (1 + ball.k)
            # u = −g1·(n_t + dt/2·w_t) − a1·a_t + ad_t
            u = [(ix("n", t, j), -g1), (ix("w", t, j), -g1 * dt / 2), (ix("a", t, j), -a1)]
            eq([(ix("v", t + 1, j), 1), (ix("v", t, j), -1)] + [(cc, -dt * v) for cc, v in u], dt * ad[t, j] + kick[t, j])
            eq([(ix("x", t + 1, j), 1), (ix("x", t, j), -1), (ix("v", t, j), -dt)] + [(cc, -h * v) for cc, v in u],
               h * ad[t, j] + dt * kick[t, j])  # a kick lands at the step's start
            eq([(ix("n", t + 1, j), 1), (ix("n", t, j), -1), (ix("w", t, j), -dt)], 0.0)
            eq([(ix("p", t + 1, j), 1), (ix("p", t, j), -1), (ix("q", t, j), -dt), (ix("a", t, j), -h)], 0.0)
            eq([(ix("q", t + 1, j), 1), (ix("q", t, j), -1), (ix("a", t, j), -dt)], 0.0)
    A_eq = coo_matrix((vals, (rows, cols)), shape=(r, nv)).tocsr()
    # inequalities
    rows, cols, vals, bub, r = [], [], [], [], 0

    def le(terms, rhs):
        nonlocal r
        for col, v in terms:
            rows.append(r)
            cols.append(col)
            vals.append(v)
        bub.append(rhs)
        r += 1

    th = 2 * np.pi * np.arange(K_DISC) / K_DISC
    for t in range(1, T + 1):
        for a in th:
            le([(ix("x", t, 0), np.cos(a)), (ix("x", t, 1), np.sin(a)), (im, 1.0)], ball.R)  # apothem R − m: around
    ts = 2 * np.pi * np.arange(K_SET) / K_SET
    for j in range(2):
        for t in range(T):
            dw = [(ix("w", t, j), 1)] + ([(ix("w", t - 1, j), -1)] if t else [])
            w0 = 0.0 if t else float(init["w"][j])
            le(dw, au.Wdot[j] * dt + w0)
            le([(cc, -v) for cc, v in dw], au.Wdot[j] * dt - w0)
    for t in range(T):  # no slip while held
        if hop[t]:
            continue
        g1, a1 = geff[t] / (1 + ball.k), 1 / (1 + ball.k)
        lim = ball.mu * geff[t] / ball.k
        for a in ts:
            terms, rhs = [], lim
            for j, cs in ((0, np.cos(a)), (1, np.sin(a))):
                terms += [(ix("n", t, j), -g1 * cs), (ix("w", t, j), -g1 * dt / 2 * cs), (ix("a", t, j), -a1 * cs)]
                rhs -= ad[t, j] * cs
            le(terms + [(isl + t, -1.0)], rhs)
    for u, (name, j, t, _) in enumerate(tie):
        le([(ix(name, t, j), 1.0), (iu + u, -1.0)], 0.0)
        le([(ix(name, t, j), -1.0), (iu + u, -1.0)], 0.0)
    A_ub = coo_matrix((vals, (rows, cols)), shape=(r, nv)).tocsr()
    lo, hi = np.full(nv, -np.inf), np.full(nv, np.inf)
    for j in range(2):
        for name, bound in (("p", au.P[j]), ("q", au.V[j]), ("w", au.W[j]), ("a", au.A[j]), ("n", float(np.sin(np.radians(au.cap[j]))))):
            ln = nU if name in ("w", "a") else nS
            lo[off[name] + j * ln: off[name] + (j + 1) * ln] = -bound
            hi[off[name] + j * ln: off[name] + (j + 1) * ln] = bound
        for name, val in (("x", x0[j]), ("v", v0[j]), ("n", init["n"][j]), ("p", init["p"][j]), ("q", init["q"][j])):
            lo[ix(name, 0, j)] = hi[ix(name, 0, j)] = val
    lo[im], hi[im] = -np.inf, ball.R - float(np.hypot(*x0))
    cost = np.zeros(nv)
    cost[im] = -1.0
    cost[isl:isl + T] = SLIP
    lo[isl:isl + T] = 0.0
    lo[iu:] = 0.0
    cost[iu:] = EPS * np.array([w for *_, w in tie]) * _jitter(len(tie))
    res = _lp(cost, A_ub, bub, A_eq, beq, np.c_[lo, hi])
    if res.status != 0:
        return {"m": float("nan"), "status": res.message}
    z = res.x

    def get(name, ln):
        return np.stack([z[off[name] + j * ln: off[name] + (j + 1) * ln] for j in range(2)], 1)

    return {"m": float(z[im]), "x": get("x", nS), "v": get("v", nS), "n": get("n", nS), "p": get("p", nS), "q": get("q", nS),
            "w": get("w", nU), "a": get("a", nU), "hop": hop}


def _lp(cost, A_ub, b_ub, A_eq, b_eq, bounds):
    """linprog with METHOD under TIME_LIMIT; a time-out (status 1) is solved again by FALLBACK, unlimited."""
    kw = {"A_ub": A_ub, "b_ub": b_ub, "A_eq": A_eq, "b_eq": b_eq, "bounds": bounds}
    res = linprog(cost, method=METHOD, options={"time_limit": TIME_LIMIT}, **kw)
    return linprog(cost, method=FALLBACK, **kw) if res.status == 1 else res


def causal(cont: np.ndarray, push: np.ndarray, kick: np.ndarray, x0, v0, au: Authority, ball: Ball, dt: float = DT) -> dict:
    """The event-causal margin: the same program, but no reaction to an event before it happens. The events
    (impulses, pushes' onsets) split the horizon at t_1 < t_2 < …; on [t_k, t_{k+1}) the plate follows the plan
    made at t_k knowing every event up to t_k and none after (the continuous parts, OU, sines and table shake,
    known throughout: they give no surprise a controller could not track). The realized trajectory on each
    piece is that plan's (its forcing is the true one there), so m = the smallest margin over the pieces.
    cont, push (T, 3) mm/s²; kick (T, 3) mm/s on the oracle grid."""
    T = len(cont)
    onset = np.flatnonzero((np.abs(kick).sum(1) > 0) | ((np.abs(push).sum(1) > 0) & np.r_[True, np.abs(push[:-1]).sum(1) == 0]))
    cuts = [0] + [int(t) for t in onset if t > 0] + [T]
    state = {"n": np.zeros(2), "p": np.zeros(2), "q": np.zeros(2), "w": np.zeros(2)}
    x, v, m = np.asarray(x0, float), np.asarray(v0, float), np.inf
    for a, b in zip(cuts[:-1], cuts[1:]):
        known_push = np.where(_push_known(push, b)[:, None], push, 0.0)
        acc = cont + known_push
        k = np.where((np.arange(T) < b)[:, None], kick, 0.0)
        before = np.where((np.arange(T) < a)[:, None], kick, 0.0)  # a hop from before this piece goes on, lands in it
        air_all, conv_all = flights(before, ball, dt)
        r = solve(acc[a:], k[a:], x, v, au, ball, dt, state, handover=b - a, air=air_all[a:], land=conv_all[a:])
        if not np.isfinite(r["m"]):
            return {"m": float("nan"), "pieces": len(cuts) - 1}
        n_seg = b - a
        seg = r["x"][: n_seg + 1]
        m = min(m, float((ball.R - np.hypot(seg[:, 0], seg[:, 1])).min()))
        x, v = r["x"][n_seg], r["v"][n_seg]
        state = {"n": r["n"][n_seg], "p": r["p"][n_seg], "q": r["q"][n_seg], "w": r["w"][n_seg - 1]}
    return {"m": m, "pieces": len(cuts) - 1}


def _push_known(push: np.ndarray, b: int) -> np.ndarray:
    """(T,) the steps of pushes whose onset is before b (a push known from its onset on, in full)."""
    on = np.abs(push).sum(1) > 0
    known = np.zeros(len(push), bool)
    t = 0
    while t < len(push):
        if on[t]:
            e = t
            while e < len(push) and on[e]:
                e += 1
            known[t:e] = t < b
            t = e
        else:
            t += 1
    return known
