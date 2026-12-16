"""A script's arithmetic, free of the session: the Script a script is (its label, trajectory, duration and push window),
the continuous peaks of its crank path (crank_motion, FINE), the speed check that slows a script to the caps (speed) and the
stretch that does it (stretched). The admission certifies with these (host/safety/admission.py); the generators (host/routines/generators)
make routines' scripts, host/session/scenarios.py the simulated scenarios."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np
from numpy.typing import ArrayLike, NDArray

from host.safety.accel import A_PLAN, peak_accel
from core.rig import rig_of


@dataclass(frozen=True)
class Script:
    label: str
    trajectory: Callable[[float], np.ndarray]
    duration: float
    push: tuple[tuple, float, float] | None = None
    many: Callable[[NDArray[np.float64]], NDArray[np.float64]] | None = (
        None  # trajectory at an array of times (m,) -> (m, 6): the same values, one call
    )


def offsets(script: Script, times: NDArray[np.float64]) -> NDArray[np.float64]:
    """`script`'s offsets at `times` (m,) -> (m, 6): its `many` where it has one, else its trajectory sample by sample (the same values)."""
    if script.many is not None:
        return np.asarray(script.many(times), float).reshape(len(times), 6)
    return np.array([np.asarray(script.trajectory(float(t)), float) for t in times]).reshape(len(times), 6)


def crank_motion(script: Script, home, rate: float, crank_q, many=None) -> tuple[float, float]:
    """(the fastest crank turn deg/s, the largest crank acceleration deg/s²) of `script` about `home`: its continuous peaks, sampled FINE times
    the host's `rate` (the rest before and after counted: safety/accel.peak_accel; the way home arrives at rest, the script fades to it).
    Continuous, not at the tick: a tick's reading is a weighted mean of the acceleration around it (the guard's three-point formula,
    host/safety/accel.py), at most this peak whatever the ticks' phase or a late tick; one tick phase measured is not. `crank_q(pose)`: the
    cranks (rad) or None; `many(poses)` (m, 6): the same for all of them, (cranks (m, legs), ok (m, legs)), one call."""
    home, dt = np.asarray(home, float), 1.0 / (rate * FINE)
    ts = np.minimum(np.arange(int(round(script.duration / dt)) + 1) * dt, script.duration)
    poses = home + offsets(script, ts)
    if many is not None:
        q, ok = many(poses)
        if (bad := np.flatnonzero(~ok.all(axis=1))).size:
            raise ValueError(f"{script.label}: out of reach at {bad[0] * dt:.2f} s")
        path = np.degrees(q)
    else:
        th = []
        for i, pose in enumerate(poses):
            q = crank_q(pose)
            if q is None:
                raise ValueError(f"{script.label}: out of reach at {i * dt:.2f} s")
            th.append(np.degrees(q))
        path = np.array(th)
    v = float(np.abs(np.diff(path, axis=0)).max() / dt) if len(path) > 1 else 0.0
    return v, peak_accel(path, dt)[0]


FINE = 8  # samples per host tick for a script's continuous peaks: the central second difference reads a peak low by about (2πf·h)²/12;
#   Excite ×0.25 (2026-11-30): 3,961.3 deg/s² at 8, 3,962.7 at 32 (0.04 %), the tick itself 3,916.9 (1.2 % low)


def speed(script: Script, home: ArrayLike, rate: float, vmax: float | None) -> dict[str, float]:
    """{peak: `script`'s fastest crank (deg/s), cap: min(vmax, the host's ceiling) (vmax 0 or None: the ceiling), k: the slow-down to it (≥ 1)}.
    The ceiling is the planner's (host/rules/plan.py `budget` w_max: Dynamics.rpm_max through the drive's ratio): one speed rule for moves and scripts."""
    if (
        vmax is not None and not 0 <= vmax < math.inf
    ):  # 0: the ceiling; a negative or non-finite cap would certify with no limit
        raise ValueError(f"speed: vmax must be a finite number >= 0 deg/s (0: the host's ceiling), got {vmax!r}")

    from host.rules.dynamics import model_for  # lazy: defers coal/mujoco/numba/scipy

    dyn = model_for(rig_of())
    ceiling = dyn.crank_speed_max
    cap = min(ceiling, vmax or ceiling)
    if not cap > 0:  # k = peak / cap would turn negative, and the max below would hide it as k = 1
        raise ValueError(f"speed: cap {cap!r} deg/s is not positive")
    peak, acc = crank_motion(script, home, rate, dyn.crank_q, dyn.crank_many)
    if not (math.isfinite(peak) and math.isfinite(acc)):  # max() below would read a NaN as "no slow-down" (k = 1)
        raise ValueError(
            f"speed: {script.label}: non-finite crank motion (peak {peak!r} deg/s, acceleration {acc!r} deg/s²)"
        )
    # 2026-11-30: the speed rule alone certified scripts: the acceleration cap is the script's too. Slowing by k divides the
    # continuous peaks by k and k² exactly (the same path in k times the time)
    return {"peak": peak, "cap": cap, "k": max(1.0, peak / cap, float(np.sqrt(acc / A_PLAN))), "accel": acc}


def stretched(script: Script, k: float) -> Script:
    """`script` k times slower (k ≥ 1): the same path. A push keeps its wrench, its window (t0, t1 s into the script) scaled by k."""
    if k <= 1.0:
        return script
    push = None if script.push is None else (script.push[0], script.push[1] * k, script.push[2] * k)
    many = None if script.many is None else (lambda ts, m=script.many: m(ts / k))
    return Script(
        f"{script.label} (×{k:.2f} slower: the speed cap)",
        lambda t: script.trajectory(t / k),
        script.duration * k,
        push,
        many,
    )
