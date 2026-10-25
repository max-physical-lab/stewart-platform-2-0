"""The event planner fast enough for the host: dock > touch > hold, per flight.

The plans and their limits are catching/oracle.py's (`within`: z in z_range,
|v| ≤ V(z), |a| ≤ A_PLAN on everything appended; the same starts, quintics,
cruise WINDOW and brakes); its replan costs 1.4–6.8 s (300–1500 meet calls,
nearly all in the touch's look-ahead), this one about a millisecond:
- the flight is closed form (`vertical`: 1-D quadratic drag, tan up, tanh
  down) on a 1 ms grid, not a 1e-4 s RK4;
- one compiled scan (catching/nbmeet.py) over the starts covers every
  candidate contact and every touch speed (U_GRID), each candidate's
  quintic sampled until its first broken limit;
- the touch's look-ahead (can the rebound be docked?) is the same fast dock
  search on the predicted rebound, its rest starts LOOK_STEP apart (the
  oracle's: HOLD_STEP). It only picks u; the next flight is planned in full
  once it is seen.
- a rising plate keeps clear of the ball by what their closing speed covers
  in STRIKE_T (the estimate's timing error): a ball that comes early meets a
  plate at rest or going down, never one coming up at it (the oracle, sure of
  the ball, plans tangent).

    replan(path, t, zb, vb, ball, events, rest=None, lag=LAG) -> None   (oracle.replan's contract)
"""

from __future__ import annotations

import copy
import math

import numpy as np

from .flight import drag_c
from . import holdhigh, nbmeet
from .machine import heave_table, z_range
from .oracle import (A_HOLD, A_PLAN, HOLD_STEP, LATENCY, MAX_TOUCHES, STILL, U_GRID, V_DOCK, WINDOW,
                     ease, path_until, resting, starts, within)
from .stroke import LAG
from .traj import G_MM, Path, ramp_time

# In-house, not CasADi/acados MPC or scipy.optimize: the decision is a contact sequence (dock > touch > hold,
# docs/catching.md §3 point 3), each candidate a closed-form quintic checked in one compiled pass; an NLP per
# candidate contact time and touch speed (~10⁴ of them per replan) would cost what the oracle's search did
# (1.4–9 s per replan) against the 10 ms the host has; this one: 0.6 ms mean, 1.3 ms max on a 1 m drop, 1.5 ms on a
# lob's 1 s rebound (oscar; the numpy pass it replaced: 22/50 ms and 161 ms, bit for bit the same plans).
DT = 1e-3  # s: the flight's grid, the candidate contacts'
SAMPLES = 24  # per candidate quintic (meet: 40)
T_MIN, T_MAX = 0.02, 0.3  # s: a segment's duration (meet's)
FLIGHT_CHUNK = 512  # flight's samples per try (its 2 s grid is 2000)
LOOK_STEP = 0.04  # s between the look-ahead's rest starts
STRIKE_T = 0.03  # s: the arrival error a rising plate allows for (≈ 3σ: σ_vz ~50 mm/s over a 0.2 s flight, ~10 mm,
# at ~1 m/s); planned tangent, a dock rising into a ball hopping 3–5 mm above struck it 61 mm up (gates, 2500 RPM)
_LIN, _LIN9, _NO = np.linspace(0, 1, SAMPLES), np.linspace(0, 1, 9), np.empty(0)


def vertical(z0: float, v0: float, ball, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Height (mm) and velocity (mm/s, up) at times t ≥ 0 of a vertical flight
    from (z0, v0) under gravity and quadratic drag (catching/flight.py's c_d)."""
    c = drag_c(ball) * 1e-3  # 1/mm
    vt = math.sqrt(G_MM / c)  # terminal speed, mm/s
    t = np.asarray(t, float)
    z, v = np.empty_like(t), np.empty_like(t)
    if v0 > 0:  # up: v = vt·tan(φ0 − g t/vt) until the apex
        phi0 = math.atan(v0 / vt)
        t_top = phi0 * vt / G_MM
        up = t <= t_top
        ph = phi0 - G_MM * t[up] / vt
        v[up], z[up] = vt * np.tan(ph), z0 + np.log(np.cos(ph) / math.cos(phi0)) / c
        z_top = z0 + math.log(1 / math.cos(phi0)) / c
        zd, vd = _down(z_top, 0.0, c, vt, t[~up] - t_top)
        z[~up], v[~up] = zd, vd
        return z, v
    return _down(z0, v0, c, vt, t)


def _down(z0, v0, c, vt, t):
    psi0 = math.atanh(min(-v0 / vt, 1 - 1e-12))
    ps = psi0 + G_MM * t / vt
    return z0 - np.log(np.cosh(ps) / math.cosh(psi0)) / c, -vt * np.tanh(ps)


def flight(z0: float, v0: float, ball, t0: float, floor: float | None = None, t_max: float = 2.0):
    """(t, ball bottom zb, vb) on the DT grid from t0 until the ball is below `floor` (mm, pose-z terms; None:
    30 below the plans' lowest z)."""
    floor = z_range()[0] - 30 if floor is None else floor
    t = np.arange(0.0, t_max, DT)
    z = v = end = t[:0]  # (t_max ≤ 0: no grid, empty)
    for m in range(FLIGHT_CHUNK, len(t) + FLIGHT_CHUNK, FLIGHT_CHUNK):  # elementwise: a prefix is the same
        z, v = vertical(z0, v0, ball, t[:m])  # numbers (numpy's SIMD tanh too), and flights are 0.15–1 s
        end = np.flatnonzero((z < floor) & (v < 0))
        if end.size:
            break
    n = end[0] + 1 if end.size else len(t)
    return t[:n] + t0, z[:n], v[:n]


def _starts(path: Path, t_last: float, rest: Path | None, step: float = HOLD_STEP):
    """oracle.starts with the rest's holds `step` apart -> (the explicit starts, the rest held, its hold times)."""
    r, times = resting(path, t_last, rest)
    first = [path]
    if r is not None and r is not path:
        first.append(r)
    elif r is not None and step != HOLD_STEP:  # at rest: the oracle's first hold, then thinned from it
        if not times.size:
            return first, None, times
        first.append(copy.deepcopy(r).cruise(times[0]))
    if r is not None and step != HOLD_STEP:
        r = first[-1]
        times = np.arange(r.t + step, t_last, step)
    return first, r, (times if r is not None else times[:0])


def _found(path: Path, t, zb, vb, rest: Path | None, step: float = HOLD_STEP, fracs=None, lead: float = 0.0):
    """Each start (in order) with an ok candidate (catching/nbmeet.py: traj.meet batched over every candidate
    contact, and touch speed `fracs`, at once) -> (start path, candidate index k (K,), ok, end v, peak acc
    (NaN where not ok)); a dock's (K,), a touch's (F, K) up to each speed's first ok (its earliest contact)."""
    first, r, times = _starts(path, t[-1], rest, step)
    n, dock = len(first), fracs is None
    ts, zs, vs, accs = (np.array([p.t for p in first], float), *(np.array([p.state[d] for p in first], float) for d in range(3)))
    if r is not None:  # each hold's start state (Path.cruise's, elementwise): no path built for one without a candidate
        z, v, _ = r.state
        ts, zs = np.concatenate([ts, times]), np.concatenate([zs, z + v * (times - r.t)])
        vs, accs = np.concatenate([vs, np.full(times.size, float(v))]), np.concatenate([accs, np.zeros(times.size)])
    fr = _NO if dock else np.asarray(fracs, float)
    j = 0
    while True:
        j, k, ok, v1, peak = nbmeet.scan(ts, zs, vs, accs, j, t, zb, vb, fr, dock, float(lead), A_HOLD if dock else np.nan,
                                         _LIN, _LIN9 * lead, *heave_table(), T_MIN, T_MAX, A_PLAN, *z_range(), STRIKE_T, G_MM,
                                         not dock)
        if j < 0:
            return
        if j < n:
            p0 = first[j]
        else:
            assert r is not None  # j >= n only with holds
            p0 = copy.deepcopy(r).cruise(times[j - n])
        yield (p0, k, ok[0], v1[0], peak[0]) if dock else (p0, k, ok, v1, peak)
        j += 1


def try_dock(path: Path, t, zb, vb, rest: Path | None = None, step: float = HOLD_STEP) -> dict | None:
    for p0, k, ok, v1, peak in _found(path, t, zb, vb, rest, step):
        slow = ok & (-vb[k] <= V_DOCK)
        order = np.flatnonzero(slow)[np.argsort(peak[slow])] if slow.any() else np.flatnonzero(ok)[np.argsort(-vb[k][ok])]
        for i in order[:3]:  # the rule's pick; the next two if the ease breaks a limit
            cand = copy.deepcopy(p0)
            cand.to(float(t[k[i]]), (float(zb[k[i]]), float(v1[i]), -G_MM))
            ease(cand, float(v1[i]))
            if within(cand, p0.t):
                path.segs, path.state, path.t = cand.segs, cand.state, cand.t
                return {"t": float(t[k[i]]), "t_end": float(t[k[i]]), "z": float(zb[k[i]]), "v": float(v1[i]),
                        "a": -G_MM, "v_ball": float(vb[k[i]]), "acc_peak": float(peak[i])}
    return None


def try_touch(path: Path, t, zb, vb, ball, rest: Path | None = None, lag: float = LAG) -> dict | None:
    """The fastest u (U_GRID) whose predicted rebound (nominal e) clears the
    plate as it brakes and can be docked, else the fastest that clears, else
    the fastest feasible, at the earliest start that has one; each at its
    earliest contact. The look-ahead's dock starts where replan will cut:
    departure + LATENCY + lag; a docking touch's plan goes on into it (r["dock"]:
    replan records it as a predicted dock), so the plate moves for the rebound
    before a frame of it is in; the rebound's own plan only refines it.""" 
    for p0, k, ok, v1, _ in _found(path, t, zb, vb, rest, fracs=U_GRID, lead=WINDOW / 2):
        best = None
        for f in range(len(U_GRID)):
            hit = np.flatnonzero(ok[f])
            if not hit.size:
                continue
            i = hit[0]
            u, tc = float(-v1[f, i]), float(t[k[i]])
            if u < 1.0:  # V(z) is 0 at the contact: no touch there (a hold is)
                continue
            cand = copy.deepcopy(p0)
            cand.to(tc - WINDOW / 2, (float(zb[k[i]]) + u * WINDOW / 2, -u, 0)).cruise(tc + WINDOW / 2)
            Tb = ramp_time(u, A_PLAN)
            cand.to(cand.t + Tb, (cand.state[0] - u * Tb / 2, 0, 0))
            if not within(cand, p0.t):
                continue
            vball, zc = float(-vb[k[i]]), float(zb[k[i]])
            up = ball.restitution * (vball - u) - u  # the predicted rebound (world, up): oracle's
            tt, bb, vv = flight(zc, up, ball, tc)
            t_cut = tc + 0.002 + LATENCY + lag
            probe = path_until(cand, t_cut)
            ts, (zs, _, _) = cand.span(tc + 0.002)
            ts, zs = ts[ts <= max(t_cut, cand.t)], zs[ts <= max(t_cut, cand.t)]
            clear = bool((np.interp(ts, tt, bb, right=-np.inf) > zs).all())  # no second contact as it brakes
            dock = try_dock(probe, tt, bb, vv, cand, LOOK_STEP) if clear else None
            docks = dock is not None
            r = {"t": tc, "t_end": tc - WINDOW / 2, "z": zc, "v": -u, "a": 0.0, "v_ball": -vball,
                 "u": u, "v_rel": vball - u, "v1": up, "dockable": docks, "clear": clear}
            if docks:  # the plan goes on into that dock: in force before the rebound is even seen
                r["dock"] = dock
            if best is None or docks or (clear and not best[1]["clear"]):
                best = (probe if docks else cand), r
            if docks:
                break
        if best:
            path.segs, path.state, path.t = best[0].segs, best[0].state, best[0].t
            return best[1]
    return None


def try_hold(path: Path, t, zb, rest: Path | None = None) -> dict | None:
    """Come to rest and let the ball bounce (oracle.try_hold)."""
    for p0 in starts(path, t[-1], rest):
        z, v, a = p0.state
        ts, (zs, _, _) = p0.span(path.t)
        hit = np.flatnonzero((zb <= z) & (t > p0.t))
        if abs(v) < STILL and abs(a) < STILL and hit.size and bool((np.interp(ts, t, zb) > zs).all()):
            path.segs, path.state, path.t = p0.segs, p0.state, p0.t
            return {"t": float(t[hit[0]]), "z": float(z)}
    return None


def replan(path: Path, t, zb, vb, ball, events: list, rest: Path | None = None, lag: float = LAG) -> None:
    """Dock if feasible, else touch, else hold; record what was planned and when (t_plan)."""
    n = sum(ev["kind"] != "dock" for ev in events)
    t_plan = path.t
    goal = holdhigh.GOAL[0]  # (catching/coheave.py: the second plan of a replan offers only a hold at a height)
    for kind, plan in ((("hold", lambda: holdhigh.try_hold_at(path, t, zb, goal, rest)),) if goal is not None else
                       (("dock", lambda: try_dock(path, t, zb, vb, rest)),
                        ("touch", lambda: try_touch(path, t, zb, vb, ball, rest, lag)),
                        ("hold", lambda: try_hold(path, t, zb, rest)))):
        r = plan() if kind == "dock" or n < MAX_TOUCHES else None
        if r:
            dock = r.pop("dock", None)
            events.append({"kind": kind, "t_plan": t_plan, **r})
            if dock:
                events.append({"kind": "dock", "t_plan": t_plan, "predicted": True, **dock})
            return
    raise ValueError(f"no feasible dock, touch or hold after {n} touches and holds")


def warm() -> None:
    """The kernels compiled or loaded from numba's cache, V(z)'s table built: off the session thread, so the
    first catch does not wait on them (compiling after a code change: ~2 s)."""
    from balance.ball import BALLS
    t, zb, vb = flight(80.0, 0.0, BALLS["golf"], 0.0)
    replan(Path(30.0, 0.0).cruise(0.01), t, zb, vb, BALLS["golf"], [])
    Path(30.0, 0.0).cruise(0.01).span(0.0)


__all__ = ["vertical", "flight", "try_dock", "try_touch", "try_hold", "replan",
           "path_until", "HOLD_STEP"]
