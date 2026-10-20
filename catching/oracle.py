"""Oracle vertical catches on the plant: a planner that knows the ball's flight.

A ball arrives on the plate's axis at v_imp mm/s (the speed it would hit a
plate held at z0). The plate's pose z is planned in quintic segments and
streamed by the host to the simulated machine (catching/stroke.py). Modes:
- "still": hold z0 (today's balancer: the ball bounces at e);
- "catch": for every ball flight, a dock if one is feasible (traj.meet: the
  plate reaches the ball's height, velocity and −g acceleration together,
  staying below it, |v| ≤ V(z) (catching/machine.py), |a| ≤ A_PLAN: no
  impact at all), else a touch: cruise down at u through the contact
  (WINDOW), then brake. u is the fastest whose predicted rebound
  (nominal e) leaves a feasible dock (one-step lookahead), else the fastest
  feasible: every touch takes out what energy the speed cap allows (the
  1-D mirror law run backwards). The flight after a touch is known
  LATENCY s after the ball leaves (a perfect estimator behind the camera's
  latency); the plan from there is cut onto the path's state at that time.

Every appended plan is checked from its start on (`within`: z within
catching/machine.py z_range, |v| ≤ V(z), |a| ≤ A_PLAN), cruises and brakes included. A replan starts on
the old plan cut where the host has streamed it (t + lag); its way to rest
is the old plan's own remainder (already checked).

Metrics: per touch, the relative speed and peak force; the dock's landing
(the first contact after it: an open-loop dock misses by mm, so the ball
lands ms off the plan at a small closing speed), the gap at the planned dock, then the largest hop and
force; the plan's peak acceleration; the drives' peak load and following
error; `settle` from the first contact until the gap stays < SEATED_MM
(None if it never does).
"""

from __future__ import annotations

import copy
from bisect import bisect_left
from operator import attrgetter

import numpy as np

from balance.sensor import CameraSpec

from . import nbpath
from .machine import heave_cap, heave_table, wait_z, z_range
from .stroke import LAG, Log, Track, ball_fall, free_fall, go_to, rig
from .traj import G_MM, Path, Seg, ease_time, meet, ramp_time

WINDOW = 0.03  # s of constant velocity around a predicted touch
A_TRACK = 30000.0  # mm/s²: the accel the machine tracks (catching/stroke.py: within the speed cap, 500 mm/s to 0.31 mm)
A_PLAN = A_TRACK / 2  # mm/s²: Catch's planned accel: gentler plans, less for the drives to saturate on (the frontier's
# paired A/B, docs/catching-frontier.md: +4.4 [+1.4, +7.4] points golf over A_TRACK; A_TRACK/4 fewer again)
A_HOLD = 2 * G_MM  # mm/s² plate deceleration with the ball on it (contact force ≤ 3 mg)
V_DOCK = 300.0  # mm/s: prefer docks where the ball falls no faster (little F5 jitter)
LATENCY = CameraSpec.latency  # s: camera latency before a perfect estimator knows a rebound (balance/sensor.py)
SEATED_MM = 0.5
MAX_TOUCHES = 8
U_GRID = np.linspace(1.0, 0.1, 10)  # touch speeds, fractions of the cap there
PICK = "fast"  # touch choice: the fastest u whose rebound docks; "slow": the one whose dock is slowest
HOLD_STEP = 0.02  # s between the start times tried from rest
STILL = 1e-9  # mm/s, mm/s²: at rest
SETTLED_HOP = 2.5  # mm above a plate at rest when the flight is known: it lands within ~23 ms < LAG +
# meet's t_min (24 ms): nothing to plan (a plate still moving down can chase it: not settled)


def ease(path: Path, v: float) -> None:
    """From a dock (falling at v < 0, acc −g) to rest, decelerating ≤ A_HOLD."""
    Ts = float(ease_time(v, A_HOLD))
    path.to(path.t + Ts, (path.state[0] + v * Ts / 2, 0, 0)).cruise(path.t + Ts + 0.5)


def within(path: Path, t0: float) -> bool:
    """From t0 on the path keeps z within z_range, |v| ≤ V(z), |a| ≤ A_PLAN (1 % slack: 1 ms samples)."""
    t = np.arange(t0, path.t + 1e-3 / 2, 1e-3)  # span's samples, checked as they are made (catching/nbpath.py)
    return bool(nbpath.within(t, *path.packed(t0), *path.tail(), *z_range(), *heave_table(), 1.01 * A_PLAN))


def starts(path: Path, t_last: float, rest: Path | None = None):
    """Where a plan may start: the path's end state now; then at rest (along
    `rest`, the uncut path this one was cut from, else braked at A_PLAN;
    skipped if that breaks a limit), holding still until each later time up to t_last."""
    yield path
    rest, times = resting(path, t_last, rest)
    if rest is None:
        return
    if rest is not path:
        yield rest
    for t0 in times:
        yield copy.deepcopy(rest).cruise(t0)


def resting(path: Path, t_last: float, rest: Path | None = None) -> tuple[Path | None, np.ndarray]:
    """starts' rest (the path itself if it is at rest; None if the brake breaks a limit) and the times it is held to."""
    z, v, a = path.state
    if abs(v) < STILL and abs(a) < STILL:  # (a cut's state is its polynomial's: ~1e-13 at rest, not 0)
        rest = path
    else:
        if rest is None or rest.t <= path.t:  # one that ended before the cut is not ahead of it (taken, the
            # plan started in the past: the host's setpoint jumped 2.6 mm in a tick)
            rest = copy.deepcopy(path)
            Tb = max(ramp_time(v, A_PLAN), 0.02)
            rest.to(rest.t + Tb, (z + v * Tb / 2, 0, 0))
        if not within(rest, path.t):
            return None, np.empty(0)
    return rest, np.arange(rest.t + HOLD_STEP, t_last, HOLD_STEP)


def dock_from(p0: Path, t, zb, vb) -> tuple[Path, dict] | None:
    """The dock (and ease) appended to a copy of p0, if one is feasible and within every limit."""
    r = meet(p0.t, p0.state, t, zb, vb, heave_cap, A_PLAN, v_dock=V_DOCK, z_lim=z_range(), ease=A_HOLD)
    if r is None:
        return None
    cand = copy.deepcopy(p0)
    cand.to(r["t_end"], (r["z"], r["v"], r["a"]))
    ease(cand, r["v"])
    return (cand, r) if within(cand, p0.t) else None


def try_dock(path: Path, t, zb, vb, rest: Path | None = None) -> dict | None:
    for p0 in starts(path, t[-1], rest):
        d = dock_from(p0, t, zb, vb)
        if d:
            path.segs, path.state, path.t = d[0].segs, d[0].state, d[0].t
            return d[1]
    return None


def try_hold(path: Path, t, zb, rest: Path | None = None) -> dict | None:
    """Come to rest and let the ball bounce (the next flight is lower): the
    first rest the plan reaches with the ball still above it all the way."""
    for p0 in starts(path, t[-1], rest):
        z, v, a = p0.state
        ts, (zs, _, _) = p0.span(path.t)
        clear = bool((np.interp(ts, t, zb) > zs).all())  # the ball above the plate until it rests
        hit = np.flatnonzero((zb <= z) & (t > p0.t))
        if abs(v) < STILL and abs(a) < STILL and clear and hit.size:
            path.segs, path.state, path.t = p0.segs, p0.state, p0.t
            return {"t": float(t[hit[0]]), "z": float(z)}
    return None


def try_touch(path: Path, t, zb, vb, e: float, ball, rest: Path | None = None, lag: float = LAG) -> dict | None:
    """Append the touch with the fastest u whose rebound can be docked (PICK
    "slow": whose dock meets the ball slowest; else the fastest feasible),
    from the earliest start that has one."""
    for p0 in starts(path, t[-1], rest):
        best = None
        for f in U_GRID:
            r = meet(p0.t, p0.state, t, zb, vb, heave_cap, A_PLAN, end_frac=f, lead=WINDOW / 2,
                     z_lim=z_range())
            if r is None:
                continue
            u = -r["v"]
            if u < 1.0:  # V(z) is 0 at the contact (outside the heave table): no touch there, a hold is
                continue
            cand = copy.deepcopy(p0)
            cand.to(r["t_end"], (r["z"], -u, 0)).cruise(r["t"] + WINDOW / 2)
            Tb = ramp_time(u, A_PLAN)
            cand.to(cand.t + Tb, (cand.state[0] - u * Tb / 2, 0, 0))
            if not within(cand, p0.t):
                continue
            v1 = e * (-r["v_ball"] - u) - u  # world, up: the predicted rebound
            tt, bb, vv = free_fall(0.0, v1, ball)
            zt = float(np.interp(r["t"], t, zb))
            tr = r["t"] + 0.002 + LATENCY + lag  # where catch() will cut: departure + latency + lag
            probe = path_until(cand, tr)
            dock = next((d for q in starts(probe, r["t"] + tt[-1], cand)
                         if (d := dock_from(q, r["t"] + tt, zt + bb, vv))), None)  # as try_dock will
            docks = dock is not None
            r = {**r, "u": u, "v_rel": -r["v_ball"] - u, "v1": v1, "dockable": docks,
                 "dock_v_ball": abs(dock[1]["v_ball"]) if docks else None}
            slower = docks and (not best or not best[1]["dockable"] or r["dock_v_ball"] < best[1]["dock_v_ball"])
            if best is None or (slower if PICK == "slow" else docks):
                best = cand, r
            if docks and PICK == "fast":
                break
        if best:
            path.segs, path.state, path.t = best[0].segs, best[0].state, best[0].t
            return best[1]
    return None


_T1 = attrgetter("t1")


def path_until(path: Path, t: float) -> Path:
    """The path cut at t (the last segment truncated, a hold past its end made
    a segment): its end state is the path's state at t, a replan's start."""
    out = Path(path.segs[0].c[0], path.segs[0].t0)
    i = bisect_left(path.segs, t, key=_T1)  # the ones ending before t, as they are (Seg is never mutated)
    out.segs = path.segs[:i] + [Seg(s.t0, min(s.t1, t), s.c) for s in path.segs[i:i + 1] if s.t0 < t]
    out.t = out.segs[-1].t1
    out.state = tuple(path.at(out.t, d) for d in range(3))
    if out.t < t:
        out.cruise(t)
    return out


def replan(path: Path, t, zb, vb, ball, events: list, rest: Path | None = None, lag: float = LAG) -> None:
    """Dock if feasible, else touch, else hold still for a bounce; record what
    was planned and when it was known (t_plan: the cut)."""
    n = sum(ev["kind"] != "dock" for ev in events)
    t_plan = path.t
    for kind, plan in (("dock", lambda: try_dock(path, t, zb, vb, rest)),
                       ("touch", lambda: try_touch(path, t, zb, vb, ball.restitution, ball, rest, lag)),
                       ("hold", lambda: try_hold(path, t, zb, rest))):
        r = plan() if kind == "dock" or n < MAX_TOUCHES else None
        if r:
            events.append({"kind": kind, "t_plan": t_plan, **r})
            return
    raise ValueError(f"no feasible dock, touch or hold after {n} touches and holds")


def catch(mode: str, v_imp: float, ball: str = "golf", z0: float | None = None, lag: float = LAG,
          tail: float = 0.6, trace: bool = False) -> dict:
    z0 = wait_z() if z0 is None else z0
    p, host, run = rig(ball)
    go_to(p, host, run, z0)
    h = float(min(max(v_imp * 0.12, 30.0), v_imp ** 2 / (2 * G_MM)))  # dropped from rest if it is that low
    t_place = p.t
    _, vz0 = ball_fall(p, h, v_imp)
    path = Path(z0, t_place).cruise(t_place + 0.005)
    events: list = []
    if mode == "still":
        path.cruise(t_place + 2.0)
    else:
        t, b, vb = free_fall(h, vz0, p.ball)
        replan(path, t + t_place, z0 + b, vb, p.ball, events, lag=lag)
    host.mode = Track(path, lag)
    p.take_load()  # the go_to move and hold are not this catch's load
    log = Log(p)
    t_end = (events[-1]["t"] if events else t_place) + tail
    seen = False
    while p.t < t_end:
        run.step()
        log.take()
        f = log.rows[-1][4]
        last = events[-1] if events else None
        if last and last["kind"] != "dock" and "settled_at" not in last and p.t > last["t"] - 0.01:
            seen |= f > 0
            if seen and f == 0:  # the ball left the plate: its flight is known LATENCY later
                t_known = p.t + LATENCY
                while p.t < t_known - 1e-9:  # logged through the latency too
                    run.step()
                    log.take()
                s, zt = p.ball_state(), p.pose()[2]
                seen = False
                cut = path_until(path, p.t + lag)  # the host has streamed the old plan up to here
                still = abs(cut.state[1]) < 1e-6 and abs(cut.state[2]) < 1e-6  # a quintic's end reads ~1e-12
                apex = s["pos"][2] + max(s["vel"][2], 0.0) ** 2 / (2 * G_MM)  # above the plate, relative
                if log.rows[-1][4] > 0 or (still and apex < SETTLED_HOP):  # a bounce too small to plan
                    events[-1]["settled_at"] = p.t
                    continue
                tt, bb, vv = free_fall(s["pos"][2], s["world_vel"][2], p.ball)
                full, path = path, cut
                replan(path, tt + p.t, zt + bb, vv, p.ball, events, rest=full, lag=lag)
                host.mode = Track(path, lag)
                t_end = events[-1]["t"] + tail
    out = metrics(log, events, mode, v_imp, p, path)
    if trace:  # every ms: t (s), plate pose z, ball bottom in pose-z terms (mm), contact force (N)
        L = log.array()[::10]
        out["trace"] = {"t": L[:, 0].tolist(), "z": L[:, 1].tolist(), "ball": (L[:, 1] + L[:, 2]).tolist(),
                        "f": L[:, 4].tolist(), "events": [{k: v for k, v in ev.items()} for ev in events]}
    return out


def metrics(log: Log, events: list, mode: str, v_imp: float, p, path: Path) -> dict:
    L, load = log.array(), np.array(log.load)
    t, gap, f = L[:, 0], L[:, 2], L[:, 4]
    contact = np.flatnonzero(f > 0)
    if not contact.size:
        raise RuntimeError("the ball never touched the plate")
    t1 = t[contact[0]]
    dock = next((ev for ev in events if ev["kind"] == "dock"), None)
    onset = np.flatnonzero((f[1:] > 0) & (f[:-1] == 0)) + 1  # a contact starts (its row before is free)
    after = onset[t[onset] >= dock["t_plan"]] if dock else onset[:0]
    land = int(after[0]) if after.size else None
    if land is not None and dock is not None:  # closing speed one step before the landing contact (no dock: no landing)
        j = max(land - 1, 0)
        v_plate = np.gradient(L[:, 1], t)
        landing = {"land_late_ms": 1e3 * (t[land] - dock["t"]), "land_v_rel": float(v_plate[j] - L[j, 3]),
                   "land_peak_N": float(f[(t >= t[land]) & (t < t[land] + 0.01)].max()),
                   "dock_gap_mm": float(np.interp(dock["t"], t, gap))}
        held = t >= t[land] + 0.005
    else:
        landing = {"land_late_ms": None, "land_v_rel": None, "land_peak_N": None, "dock_gap_mm": None}
        held = t >= t1 + 0.005
    unseated = np.flatnonzero(gap > SEATED_MM)
    touches = [ev for ev in events if ev["kind"] == "touch"]
    peaks = [float(f[(t >= ev["t"] - 0.01) & (t < ev["t"] + 0.01)].max()) for ev in touches]
    ts = np.arange(path.segs[0].t0, path.t, 1e-3)
    zs, acc = np.array([path.at(x) for x in ts]), np.array([path.at(x, 2) for x in ts])
    return {"mode": mode, "ball": p.ball.name, "v_imp": v_imp, "h_equiv_mm": v_imp ** 2 / (2 * G_MM),
            "touches": len(touches), "holds": sum(ev["kind"] == "hold" for ev in events), "touch_v_rel": [ev["v_rel"] for ev in touches], "touch_peak_N": peaks,
            "first_peak_N": float(f[(t >= t1) & (t < t1 + 0.004)].max()),
            "dock_v": -dock["v"] if dock else None, "docked": dock is not None,
            "hop_mm": float(gap[held].max()) if held.any() else None,
            "peak_N_after": float(f[held].max()) if held.any() else None,
            "plan_acc_max": float(np.abs(acc).max()), "load_max": float(load.max()),
            "follow_err_deg": float(np.degrees(log.err)), "over23_ms": 1e3 * log.over, "tripped": log.tripped,
            "settle": (None if gap[-1] > SEATED_MM else
                       float(t[unseated[-1]] - t1) if unseated.size and unseated[-1] > contact[0] else 0.0), **landing,
            "z_min": float(zs.min()), "z_max": float(zs.max()), "weight_N": p.ball.mass * 9.81}
