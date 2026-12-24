"""What the balance law is told of a ball (control/estimator.py BallKF.state), written out for the tests that run the law without the filter."""

import math

import numpy as np


def ball_at(pos=(0.0, 0.0), vel=(0.0, 0.0), pull=(0.0, 0.0), drag: float = 0.0, lies: bool = False, level=(0.0, 0.0), seen: float = math.inf) -> dict:
    """A ball at `pos` going at `vel` (mm, mm/s), pulled by `pull` where it is on a plate with the `level` (mm/s²), last `seen` then (s; the default: now)."""
    v = np.array(vel, float)
    p = np.array(pull, float)
    return {
        "ok": True,
        "pos": np.array(pos, float),
        "vel": v,
        "lies": lies,
        "pull": p,
        "drag": drag,
        "holds": drag > 0,
        "bias": p - drag * v / max(float(np.hypot(*v)), 1e-9),
        "level": np.array(level, float),
        "seen": seen,
    }


def no_ball(level=(0.0, 0.0)) -> dict:
    return {"ok": False, "level": np.array(level, float)}
