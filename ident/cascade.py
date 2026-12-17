"""One drive's F5 cascade on its shaft in numba, for fitting: hw/servo.py Servo STEP with acc = 0 (the reference
jumps to each target) integrated the plant's way (semi-implicit Euler at the servo's DT), the commands delayed by td.
The ceilings are plant/kernel.py's own (`ceiling`: the dq tables or P/ω). `gamma`: a constant acceleration (rad/s²),
what gravity, friction and the plate's pull add on that shaft.

The F5 hold (firmware/g474/core/fw_slots.c `slot`; hw/drive.py Drive.f5): a locked drive takes a target at its F5 tick plus the
drive's dead time, and keeps it until the next F5 takes effect, HOLD seconds later. So the target a step acts on is a boxcar of width
HOLD starting at the command's action time (td after the host tick): the trailing window [t − td − HOLD, t − td] of the delayed
command, magnitude sinc(π f HOLD) (about −9 % at the multisine's 79 Hz line), zero phase lag beyond td. `simulate` integrates the
boxcar exactly (a piecewise-linear command's cumulative integral), so the fit's td is the action delay (host tick → shaft starts),
the convention of ident/sim.py chain_delay and the tests. Its hold centre is td + HOLD/2 later; a centred boxcar would read td
HOLD/2 larger (measured 2026-12-03: emulated target vs a boxcar fit, centred 2.980 ms, trailing 1.500 ms, truth 1.495 ms)."""

from __future__ import annotations

import numba
import numpy as np

from hw.drive import DRIVE_TICK
from host.base.fwcfg import const
from plant.kernel import DT, KP, KV, ceiling
from source.jitcache import fresh

fresh(__file__)

HOLD = (
    const("PATTERN") * DRIVE_TICK / const("F5N")
)  # s: the F5 hold of a locked drive (a pattern of PATTERN ticks, F5N F5s in it; 3 ticks at 3/1)


@numba.njit(cache=True)
def _area(ts, xs, cs, theta0, u, j):
    """∫ of the command stream from −∞ to u (the stream piecewise linear through (ts, xs); theta0 before its first sample, the
    last value held after its last), and the segment index to start from for the next, later u."""
    n = len(ts)
    if u <= ts[0]:
        return theta0 * (u - ts[0]), 0
    if u >= ts[n - 1]:
        return cs[n - 1] + xs[n - 1] * (u - ts[n - 1]), n - 1
    while ts[j + 1] <= u:
        j += 1
    d = u - ts[j]
    s = (xs[j + 1] - xs[j]) / (ts[j + 1] - ts[j])
    return cs[j] + xs[j] * d + 0.5 * s * d * d, j


@numba.njit(cache=True)
def simulate(P, t_cmd, x_cmd, v_cap, td, gamma, t_out, theta0, out, hold):
    """θ (motor rad) at t_out (sorted) for targets x_cmd sent at t_cmd (sorted), each acting td later and held for `hold` s
    (the trailing boxcar: see the module doc), the drive at rest at theta0 at t_out[0]; v_cap: the F5 speed field (rad/s).
    Fills and returns `out`."""
    dt = P[DT]
    n = len(t_cmd)
    cs = np.zeros(
        n
    )  # cs[j] = ∫ from t_cmd[0] to t_cmd[j] of the command (trapezoid: exact for the piecewise-linear stream)
    for j in range(1, n):
        cs[j] = cs[j - 1] + 0.5 * (x_cmd[j] + x_cmd[j - 1]) * (t_cmd[j] - t_cmd[j - 1])
    t, theta, omega = t_out[0], theta0, 0.0
    m, j = len(t_out), 1
    lo = hi = 0
    out[0] = theta
    while j < m:
        tm = t + 0.5 * dt  # the target the step acts on: the hold's mean over the step's middle
        a_hi, hi = _area(t_cmd, x_cmd, cs, theta0, tm - td, hi)
        a_lo, lo = _area(t_cmd, x_cmd, cs, theta0, tm - td - hold, lo)
        tgt = (a_hi - a_lo) / hold
        tn = t + dt
        e = P[KP] * (tgt - theta)
        w = -v_cap if e < -v_cap else (v_cap if e > v_cap else e)
        a = P[KV] * (w - omega)
        c = ceiling(P, a, omega)
        a = -c if a < -c else (c if a > c else a)
        omega += (a + gamma) * dt
        nxt = theta + omega * dt
        while j < m and t_out[j] <= tn:
            out[j] = theta + (nxt - theta) * (t_out[j] - t) / dt
            j += 1
        theta, t = nxt, tn
    return out
