"""The host's setpoint stream as the RL model's actuator inputs: per DOF its own delay, on the MuJoCo substeps.

The setpoint is held between host ticks; DOF j's plate joint sees it T_j
late (rl/fit.py). On substeps dt apart the switch between two ticks falls
inside a substep: the substep gets the time-weighted mean of the two values
(the drive's response to a step inside a substep, to first order).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)


@numba.njit(cache=True)
def delayed(sp, t0, tick, ts, delay, out):
    """out[k] = mean over substep [ts[k], ts[k] + dt) of sp held per tick (tick i at t0 + i·tick), delay late.
    sp (n, ) per tick; ts (m+1,) the substep edges; delay s."""
    n = sp.shape[0]
    for k in range(ts.shape[0] - 1):
        a, b = ts[k] - delay - t0, ts[k + 1] - delay - t0
        acc = 0.0
        x = a
        while x < b - 1e-15:
            i = int(math.floor(x / tick + 1e-9))
            nxt = min(b, (i + 1) * tick)
            v = sp[min(max(i, 0), n - 1)]
            acc += v * (nxt - x)
            x = nxt
        out[k] = acc / (b - a)
    return out


def controls(sp: np.ndarray, t0: float, tick: float, t_start: float, nstep: int, dt: float, delays) -> np.ndarray:
    """(nstep, ndof) actuator inputs from per-tick setpoints sp (n, ndof) starting at t0, substeps from t_start."""
    ts = t_start + dt * np.arange(nstep + 1)
    out = np.empty((nstep, sp.shape[1]))
    for j in range(sp.shape[1]):
        out[:, j] = delayed(np.ascontiguousarray(sp[:, j]), t0, tick, ts, float(delays[j]), np.empty(nstep))
    return out
