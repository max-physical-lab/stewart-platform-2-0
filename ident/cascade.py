"""One drive's F5 cascade on its shaft in numba, for fitting: balance/servo.py Servo.step with acc = 0 (the reference
jumps to each target) integrated the plant's way (semi-implicit Euler at the servo's DT), the commands delayed by td.
The ceilings are balance/kernel.py's own (`ceiling`: the dq tables or P/ω). `gamma`: a constant acceleration (rad/s²),
what gravity, friction and the plate's pull add on that shaft."""

from __future__ import annotations

import numba

from balance.kernel import DT, KP, KV, ceiling
from source.jitcache import fresh

fresh(__file__)


@numba.njit(cache=True)
def simulate(P, t_cmd, x_cmd, v_cap, td, gamma, t_out, theta0, out):
    """θ (motor rad) at t_out (sorted) for targets x_cmd sent at t_cmd (sorted, delayed td), the drive at rest at
    theta0 at t_out[0]; v_cap: the F5 speed field (rad/s). Fills and returns `out`."""
    dt = P[DT]
    t, theta, omega, target = t_out[0], theta0, 0.0, theta0
    n, m, idx = len(t_cmd), len(t_out), 0
    while idx < n and t_cmd[idx] + td <= t:
        target = x_cmd[idx]
        idx += 1
    out[0] = theta
    j = 1
    while j < m:
        while idx < n and t_cmd[idx] + td <= t:
            target = x_cmd[idx]
            idx += 1
        tn = t + dt
        tgt = target  # a command due inside this step acts for the rest of it: the response is smooth in td
        if idx < n and t_cmd[idx] + td < tn:
            tgt = target + (x_cmd[idx] - target) * (tn - t_cmd[idx] - td) / dt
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
