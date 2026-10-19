"""The event planner fast enough for the host: dock > touch > hold, per flight.

The plans and their limits are catching/oracle.py's (`within`: z ≥ Z_MIN,
|v| ≤ V(z), |a| ≤ A_PLAN on everything appended; the same starts, quintics,
cruise WINDOW and brakes); its replan costs 1.4–6.8 s (300–1500 meet calls,
nearly all in the touch's look-ahead), this one milliseconds:
- the flight is closed form (`vertical`: 1-D quadratic drag, tan up, tanh
  down) on a 1 ms grid, not a 1e-4 s RK4;
- one batched solve (`_meet`, Horner) per start covers every candidate
  contact and every touch speed (U_GRID) at once;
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
from .machine import heave_cap
from .oracle import (A_HOLD, A_PLAN, HOLD_STEP, LATENCY, MAX_TOUCHES, STILL, U_GRID, V_DOCK, WINDOW, Z_MIN,
                     ease, path_until, starts, within)
from .stroke import LAG
from .traj import G_MM, Path, quintics, ramp_time

# In-house, not CasADi/acados MPC or scipy.optimize: the decision is a contact sequence (dock > touch > hold,
# docs/catching.md §3 point 3), each candidate a closed-form quintic checked in one batched numpy pass; an NLP per
# candidate contact time and touch speed (~10³ of them per replan) would cost what the oracle's search did
# (1.4–9 s per replan) against the 10 ms the host has; this one: 2–60 ms (felix).
DT = 1e-3  # s: the flight's grid, the candidate contacts'
SAMPLES = 24  # per candidate quintic (meet: 40)
T_MIN, T_MAX = 0.02, 0.3  # s: a segment's duration (meet's)
LOOK_STEP = 0.04  # s between the look-ahead's rest starts
STRIKE_T = 0.03  # s: the arrival error a rising plate allows for (≈ 3σ: σ_vz ~50 mm/s over a 0.2 s flight, ~10 mm,
# at ~1 m/s); planned tangent, a dock rising into a ball hopping 3–5 mm above struck it 61 mm up (gates, 2500 RPM)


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


def flight(z0: float, v0: float, ball, t0: float, floor: float = Z_MIN - 30, t_max: float = 2.0):
    """(t, ball bottom zb, vb) on the DT grid from t0 until the ball is below `floor` (mm, pose-z terms)."""
    t = np.arange(0.0, t_max, DT)
    z, v = vertical(z0, v0, ball, t)
    end = np.flatnonzero((z < floor) & (v < 0))
    n = end[0] + 1 if end.size else len(t)
    return t[:n] + t0, z[:n], v[:n]


def _horner(c: np.ndarray, tau: np.ndarray):
    """z, v, a of (..., 6) coefficients at tau (..., S)."""
    c = c[..., None, :]
    z = c[..., 5]
    for j in (4, 3, 2, 1, 0):
        z = z * tau + c[..., j]
    v = (((5 * c[..., 5] * tau + 4 * c[..., 4]) * tau + 3 * c[..., 3]) * tau + 2 * c[..., 2]) * tau + c[..., 1]
    a = ((20 * c[..., 5] * tau + 12 * c[..., 4]) * tau + 6 * c[..., 3]) * tau + 2 * c[..., 2]
    return z, v, a


def _meet(t_s: float, start: tuple, t, zb, vb, fracs=None, lead: float = 0.0, ease_a: float | None = None):
    """traj.meet batched: dock (fracs None) -> (candidate index k (K,), ok (K,), end v, peak acc);
    touch -> ok (F, K) for every speed fraction in `fracs`, end v (F, K)."""
    k = np.flatnonzero((t >= t_s + T_MIN + lead - 1e-9) & (t <= t_s + T_MAX + lead + 1e-9) & (vb <= 0))
    if not k.size:
        return k, None, None, None
    dock = fracs is None
    F = 1 if dock else len(fracs)
    zk, vk, tk = zb[k], vb[k], t[k]
    v1 = np.broadcast_to(vk, (F, k.size)) if dock else -np.asarray(fracs)[:, None] * heave_cap(zk)[None, :]
    a1 = np.full((F, k.size), -G_MM if dock else 0.0)
    z1 = zk[None, :] - v1 * lead
    T = np.broadcast_to(tk - lead - t_s, (F, k.size))
    c = quintics(T, start, (z1, v1, a1))
    tau = T[..., None] * np.linspace(0, 1, SAMPLES)
    z, v, acc = _horner(c, tau)
    peak = np.abs(acc).max(-1)
    ok = ((np.abs(v) <= heave_cap(z)).all(-1) & (peak <= A_PLAN) & (z.min(-1) >= Z_MIN)
          & (z1 >= Z_MIN) & (np.abs(v1) <= heave_cap(z1)))
    if dock and ease_a is not None:
        ok &= z1 - np.abs(v1) * (1.875 * np.abs(v1) / ease_a + 0.02) / 2 >= Z_MIN
    if not dock:
        ok &= (zk >= Z_MIN) & (np.abs(v1) <= heave_cap(zk)) & (vk < v1)
    idx = np.nonzero(ok)
    if idx[0].size:  # the ball's clearance only where every other limit holds (the same values, fewer rows)
        x, vv = t_s + tau[idx], v[idx]
        zt, vt = np.interp(x, t, zb), np.interp(x, t, vb)
        below = (zt - z[idx] >= np.where(vv > 0, (vv - vt) * STRIKE_T, 0.0) - 1e-6).all(-1)
        if not dock:  # the cruise into the contact
            s2 = np.linspace(0, 1, 9) * lead
            zc = z1[idx][..., None] + v1[idx][..., None] * s2
            below &= (np.interp(tk[idx[1]][:, None] - lead + s2, t, zb) - zc >= -1e-6).all(-1)
        ok[idx] = below
    return k, (ok[0] if dock else ok), (v1[0] if dock else v1), (peak[0] if dock else peak)


def _starts(path: Path, t_last: float, rest: Path | None, step: float):
    """oracle.starts with the rest starts `step` apart."""
    it = starts(path, t_last, rest)
    yield next(it)  # the path's end state
    if step == HOLD_STEP:
        yield from it
        return
    for p0 in it:  # at rest, then held to each later time: the oracle's grid, thinned
        yield p0
        r = p0
        break
    else:
        return
    for t0 in np.arange(r.t + step, t_last, step):
        yield copy.deepcopy(r).cruise(t0)


def try_dock(path: Path, t, zb, vb, rest: Path | None = None, step: float = HOLD_STEP) -> dict | None:
    for p0 in _starts(path, t[-1], rest, step):
        k, ok, v1, peak = _meet(p0.t, p0.state, t, zb, vb, ease_a=A_HOLD)
        if ok is None or not ok.any():
            continue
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
    for p0 in starts(path, t[-1], rest):
        k, ok, v1, _ = _meet(p0.t, p0.state, t, zb, vb, fracs=U_GRID, lead=WINDOW / 2)
        if ok is None or not ok.any():
            continue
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
    for kind, plan in (("dock", lambda: try_dock(path, t, zb, vb, rest)),
                       ("touch", lambda: try_touch(path, t, zb, vb, ball, rest, lag)),
                       ("hold", lambda: try_hold(path, t, zb, rest))):
        r = plan() if kind == "dock" or n < MAX_TOUCHES else None
        if r:
            dock = r.pop("dock", None)
            events.append({"kind": kind, "t_plan": t_plan, **r})
            if dock:
                events.append({"kind": "dock", "t_plan": t_plan, "predicted": True, **dock})
            return
    raise ValueError(f"no feasible dock, touch or hold after {n} touches and holds")


__all__ = ["vertical", "flight", "try_dock", "try_touch", "try_hold", "replan",
           "path_until", "HOLD_STEP"]
