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

Every appended plan is checked from its start on (`within`: z ≥ Z_MIN,
|v| ≤ V(z), |a| ≤ A_PLAN), cruises and brakes included. A replan starts on
the old plan cut where the host has streamed it (t + lag); its way to rest
is the old plan's own remainder (already checked).

Metrics: per touch, the relative speed and peak force; the dock's landing
(the first contact after it: an open-loop dock misses by mm, so the ball
lands late at a small closing speed), its miss, then the largest hop and
force; the plan's peak acceleration; the drives' peak load and following
error; `settle` from the first contact until the gap stays < SEATED_MM
(None if it never does).
"""

from __future__ import annotations

import copy
import json
import math

import numpy as np

from .machine import heave_cap
from .stroke import LAG, Log, Track, ball_fall, free_fall, go_to, rig
from .traj import G_MM, Path, Seg, ease_time, meet, ramp_time

WINDOW = 0.03  # s of constant velocity around a predicted touch
A_PLAN = 30000.0  # mm/s²: planned accel (catching/stroke.py: within the speed cap, 500 mm/s tracked to 0.24 mm)
A_HOLD = 2 * G_MM  # mm/s² plate deceleration with the ball on it (contact force ≤ 3 mg)
V_DOCK = 300.0  # mm/s: prefer docks where the ball falls no faster (little F5 jitter)
LATENCY = 0.02  # s: camera latency before a perfect estimator knows a rebound
Z_MIN = -15.0  # mm: lowest planned pose z: the R1 stop at the center is z −20.4 (stroke(800, 15000) rode
# it), less the error ball (1.5), tracking (≤ 0.4) and margin
SEATED_MM = 0.5
MAX_TOUCHES = 8
LADDER = (0.01, 0.02, 0.04, 0.07, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0)  # m drops
SHOW = ("ball", "mode", "h_m", "v_imp", "touches", "hop_mm", "land_v_rel", "first_peak_N", "settle",
        "follow_err_deg", "tripped", "error")
U_GRID = np.linspace(1.0, 0.1, 10)  # touch speeds, fractions of the cap there
HOLD_STEP = 0.02  # s between the start times tried from rest


def ease(path: Path, v: float) -> None:
    """From a dock (falling at v < 0, acc −g) to rest, decelerating ≤ A_HOLD."""
    Ts = float(ease_time(v, A_HOLD))
    path.to(path.t + Ts, (path.state[0] + v * Ts / 2, 0, 0)).cruise(path.t + Ts + 0.5)


def within(path: Path, t0: float) -> bool:
    """From t0 on the path keeps z ≥ Z_MIN, |v| ≤ V(z), |a| ≤ A_PLAN (1 % slack: 1 ms samples)."""
    _, (z, v, a) = path.span(t0)
    return bool((z >= Z_MIN).all() and (np.abs(v) <= 1.01 * heave_cap(z) + 1).all()
                and (np.abs(a) <= 1.01 * A_PLAN).all())


def starts(path: Path, t_last: float, rest: Path | None = None):
    """Where a plan may start: the path's end state now; then at rest (along
    `rest`, the uncut path this one was cut from, else braked at A_PLAN;
    skipped if that breaks a limit), holding still until each later time up to t_last."""
    yield path
    z, v, a = path.state
    if v == 0 and a == 0:
        rest = path
    else:
        if rest is None:
            rest = copy.deepcopy(path)
            Tb = max(ramp_time(v, A_PLAN), 0.02)
            rest.to(rest.t + Tb, (z + v * Tb / 2, 0, 0))
        if not within(rest, path.t):
            return
        yield rest
    for t0 in np.arange(rest.t + HOLD_STEP, t_last, HOLD_STEP):
        yield copy.deepcopy(rest).cruise(t0)


def try_dock(path: Path, t, zb, vb, rest: Path | None = None) -> dict | None:
    for p0 in starts(path, t[-1], rest):
        r = meet(p0.t, p0.state, t, zb, vb, heave_cap, A_PLAN, v_dock=V_DOCK, z_min=Z_MIN, ease=A_HOLD)
        if r:
            cand = copy.deepcopy(p0)
            cand.to(r["t_end"], (r["z"], r["v"], r["a"]))
            ease(cand, r["v"])
            if within(cand, p0.t):
                path.segs, path.state, path.t = cand.segs, cand.state, cand.t
                return r
    return None


def try_touch(path: Path, t, zb, vb, e: float, ball, rest: Path | None = None) -> dict | None:
    """Append the touch with the fastest u whose rebound can be docked (else
    the fastest feasible), from the earliest start that has one."""
    for p0 in starts(path, t[-1], rest):
        best = None
        for f in U_GRID:
            r = meet(p0.t, p0.state, t, zb, vb, heave_cap, A_PLAN, end_frac=f, lead=WINDOW / 2, z_min=Z_MIN)
            if r is None:
                continue
            u = -r["v"]
            cand = copy.deepcopy(p0)
            cand.to(r["t_end"], (r["z"], -u, 0)).cruise(r["t"] + WINDOW / 2)
            Tb = ramp_time(u, A_PLAN)
            cand.to(cand.t + Tb, (cand.state[0] - u * Tb / 2, 0, 0))
            if not within(cand, p0.t):
                continue
            v1 = e * (-r["v_ball"] - u) - u  # world, up: the predicted rebound
            tt, bb, vv = free_fall(0.0, v1, ball)
            zt = float(np.interp(r["t"], t, zb))
            tr = r["t"] + 0.002 + LATENCY
            probe = path_until(cand, tr)
            docks = any(meet(q.t, q.state, r["t"] + tt, zt + bb, vv, heave_cap, A_PLAN, v_dock=V_DOCK,
                             z_min=Z_MIN, ease=A_HOLD) for q in starts(probe, r["t"] + tt[-1], cand))
            r = {**r, "u": u, "v_rel": -r["v_ball"] - u, "v1": v1, "dockable": docks}
            if best is None or docks:
                best = cand, r
            if docks:
                break
        if best:
            path.segs, path.state, path.t = best[0].segs, best[0].state, best[0].t
            return best[1]
    return None


def path_until(path: Path, t: float) -> Path:
    """The path cut at t (the last segment truncated, a hold past its end made
    a segment): its end state is the path's state at t, a replan's start."""
    out = Path(path.segs[0].c[0], path.segs[0].t0)
    for s in path.segs:
        if s.t0 < t:
            out.segs.append(Seg(s.t0, min(s.t1, t), s.c))
    out.t = out.segs[-1].t1
    out.state = tuple(path.at(out.t, d) for d in range(3))
    if out.t < t:
        out.cruise(t)
    return out


def replan(path: Path, t, zb, vb, ball, events: list, rest: Path | None = None) -> None:
    """Dock if feasible, else touch; record what was planned."""
    touches = sum(ev["kind"] == "touch" for ev in events)
    r = try_dock(path, t, zb, vb, rest)
    if r:
        events.append({"kind": "dock", **r})
        return
    r = try_touch(path, t, zb, vb, ball.restitution, ball, rest) if touches < MAX_TOUCHES else None
    if r is None:
        raise ValueError(f"no feasible dock or touch after {touches} touches")
    events.append({"kind": "touch", **r})


def catch(mode: str, v_imp: float, ball: str = "golf", z0: float = 85.0, lag: float = LAG,
          tail: float = 0.6, trace: bool = False) -> dict:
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
        replan(path, t + t_place, z0 + b, vb, p.ball, events)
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
        if last and last["kind"] == "touch" and p.t > last["t"] - 0.01:
            seen |= f > 0
            if seen and f == 0:  # the ball left the plate: its flight is known LATENCY later
                t_known = p.t + LATENCY
                while p.t < t_known - 1e-9:  # logged through the latency too
                    run.step()
                    log.take()
                s, zt = p.ball_state(), p.pose()[2]
                tt, bb, vv = free_fall(s["pos"][2], s["world_vel"][2], p.ball)
                full = path
                path = path_until(full, p.t + lag)  # the host has streamed the old plan up to here
                replan(path, tt + p.t, zt + bb, vv, p.ball, events, rest=full)
                host.mode = Track(path, lag)
                t_end, seen = events[-1]["t"] + tail, False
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
    after = np.flatnonzero((f > 0) & (t >= dock["t"] - 0.01)) if dock else np.array([], int)
    land = int(after[0]) if after.size else None
    if land is not None:  # closing speed one step before the landing contact
        j = max(land - 1, 0)
        v_plate = np.gradient(L[:, 1], t)
        landing = {"land_late_ms": 1e3 * (t[land] - dock["t"]), "land_v_rel": float(v_plate[j] - L[j, 3]),
                   "land_peak_N": float(f[(t >= t[land]) & (t < t[land] + 0.01)].max()),
                   "dock_miss_mm": float(np.nanmax(gap[(t >= dock["t"]) & (t < t[land])], initial=0.0))}
        held = t >= t[land] + 0.005
    else:
        landing = {"land_late_ms": None, "land_v_rel": None, "land_peak_N": None, "dock_miss_mm": None}
        held = t >= t1 + 0.005
    unseated = np.flatnonzero(gap > SEATED_MM)
    touches = [ev for ev in events if ev["kind"] == "touch"]
    peaks = [float(f[(t >= ev["t"] - 0.01) & (t < ev["t"] + 0.01)].max()) for ev in touches]
    ts = np.arange(path.segs[0].t0, path.t, 1e-3)
    zs, acc = np.array([path.at(x) for x in ts]), np.array([path.at(x, 2) for x in ts])
    return {"mode": mode, "ball": p.ball.name, "v_imp": v_imp, "h_equiv_mm": v_imp ** 2 / (2 * G_MM),
            "touches": len(touches), "touch_v_rel": [ev["v_rel"] for ev in touches], "touch_peak_N": peaks,
            "first_peak_N": float(f[(t >= t1) & (t < t1 + 0.004)].max()),
            "dock_v": -dock["v"] if dock else None, "docked": dock is not None,
            "hop_mm": float(gap[held].max()) if held.any() else None,
            "peak_N_after": float(f[held].max()) if held.any() else None,
            "plan_acc_max": float(np.abs(acc).max()), "load_max": float(load.max()),
            "follow_err_deg": float(np.degrees(log.err)), "tripped": log.tripped,
            "settle": (None if gap[-1] > SEATED_MM else
                       float(t[unseated[-1]] - t1) if unseated.size and unseated[-1] > contact[0] else 0.0), **landing,
            "z_min": float(zs.min()), "z_max": float(zs.max()), "weight_N": p.ball.mass * 9.81}


def sweep(heights_m=LADDER, balls=("golf", "pingpong")) -> list[dict]:
    """Drops from rest h m above the plate (impact speed with drag: catching/drop.py)."""
    from .drop import impact_speed
    from balance.ball import BALLS

    out = []
    for ball in balls:
        for h, v in zip(heights_m, 1e3 * impact_speed(heights_m, BALLS[ball])):
            for mode in ("still", "catch"):
                try:
                    out.append({"h_m": h, **catch(mode, float(v), ball)})
                except (ValueError, RuntimeError) as err:
                    out.append({"h_m": h, "mode": mode, "ball": ball, "v_imp": float(v), "error": str(err)})
                print(json.dumps({k: out[-1].get(k) for k in SHOW}), flush=True)
    return out


def main() -> None:
    import argparse
    from pathlib import Path as FPath

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-o", "--out", default="design/out/catching")
    out = FPath(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    traces = {f"{b}-{h}": catch("catch", math.sqrt(2 * G_MM * h), b, trace=True)["trace"]
              for b in ("golf", "pingpong") for h in (100, 1000)}
    (out / "oracle_traces.json").write_text(json.dumps(traces))
    (out / "oracle.json").write_text(json.dumps(sweep(), indent=1))


if __name__ == "__main__":
    main()
