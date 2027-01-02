"""A script's crank arithmetic, free of the session: the continuous peaks of its crank path (crank_motion, FINE) and the speed check that says how much
to slow it to the caps (speed). The admission certifies with these (host/safety/admission.py); the Script itself, and the stretch, are
hwc.serve.routines.script's."""

from __future__ import annotations

import math

import numpy as np
from hwc.serve.routines.script import Script, offsets
from numpy.typing import ArrayLike

from core.rig import rig_of
from host.safety.accel import A_PLAN, peak_accel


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
