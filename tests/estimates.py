"""What the balance law is told of a ball (control/estimator.py BallKF.state), written out for the tests that run the law without the filter."""

import math
from typing import Any

import numpy as np
from numpy.typing import ArrayLike


def ball_at(
    pos: ArrayLike = (0.0, 0.0),
    vel: ArrayLike = (0.0, 0.0),
    pull: ArrayLike = (0.0, 0.0),
    drag: float = 0.0,
    lies: bool = False,
    level: ArrayLike = (0.0, 0.0),
    seen: float = math.inf,
    fades: float = 0.0,
    heavy: ArrayLike = (0.0, 0.0, 0.0),
    radius: float = 20.0,
) -> dict[str, Any]:
    """A ball at `pos` going at `vel` (mm, mm/s), pulled by `pull` where it is on a plate with the `level` (mm/s²), last `seen` then (s; the default: now), and rolling out
    of that pull at the rate `fades` (1/s); `heavy` its heavy side's pull (mm/s², plate frame) and `radius` (mm) the radius it turns with."""
    v = np.array(vel, float)
    p = np.array(pull, float)
    return {
        "ok": True,
        "pos": np.array(pos, float),
        "vel": v,
        "lies": lies,
        "pull": p,
        "heavy": np.array(heavy, float),
        "vel_var": 0.0,
        "vel_heavy_cov": 0.0,
        "heavy_var": 0.0,
        "radius": radius,
        "drag": drag,
        "holds": drag > 0,
        "free": drag == 0,
        "sigma": 0.0,
        "bias": p - drag * v / max(float(np.hypot(*v)), 1e-9),
        "level": np.array(level, float),
        "fades": fades,
        "seen": seen,
    }


def no_ball(level: ArrayLike = (0.0, 0.0)) -> dict[str, Any]:
    return {"ok": False, "level": np.array(level, float)}
