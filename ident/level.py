"""Level from a ball held at rest: the setpoint at which the plate stands level.

The Balance mode (host/modes.py) holds the ball still by tilting the plate, and its integral takes out whatever
the filter's bias has not learned yet (balance/control.py): a ball at rest on a plate means the plate is level
(to the rolling friction's dead band), whatever the encoders' zero error made of the setpoint. So the mean setpoint
of a settled hold IS a pose at which the true tilt is 0: one `tilt` row of ident/homing.py, read from the host's
own log (t, setpoint, the filter's ball estimate), the same on the sim's and the real machine's.

Settled: the filter's speed under SPEED and its position within RADIUS of its mean for WINDOW s. The mean's own
error is read off the window's blocks (their scatter), and the dead band (FLOOR, ASSUMED until measured: the ball
at rest on a tilted plate, ident/bringup §2) is added in quadrature.
"""

from __future__ import annotations

import numpy as np

WINDOW = 0.8  # s the setpoint is averaged over
SPEED = 25.0  # mm/s: the filter's ball speed under which it is at rest
RADIUS = 6.0  # mm: and its position within this of the window's mean
BLOCKS = 4
FLOOR = 0.03  # deg: the tilt the ball's rolling resistance hides (sim: 2e-5 m / 21 mm = 0.054° as a dead band, half of it
# one-sided; ASSUMED, ident/bringup §2 measures it)


def settled(t, est_pos, est_vel, window: float = WINDOW) -> int | None:
    """The first index i such that the window ending at t[i] is at rest, or None."""
    est_pos, est_vel = np.asarray(est_pos), np.asarray(est_vel)
    for i in np.where(t >= t[0] + window)[0]:
        w = (t > t[i] - window) & (t <= t[i])
        p, v = est_pos[w], est_vel[w]
        if np.isnan(p).any():
            continue
        if np.hypot(*v.T).max() < SPEED and np.hypot(*(p - p.mean(0)).T).max() < RADIUS:
            return int(i)
    return None


def equilibrium(t, cmd, est_pos, est_vel, window: float = WINDOW) -> dict | None:
    """The first settled window's mean setpoint (mm, deg), its tilt error (deg, per axis) and the time it was
    reached; None if the hold never settled."""
    t, cmd = np.asarray(t), np.asarray(cmd)
    i = settled(t, est_pos, est_vel, window)
    if i is None:
        return None
    w = (t > t[i] - window) & (t <= t[i])
    blocks = np.array_split(cmd[w], BLOCKS)
    means = np.array([b.mean(0) for b in blocks])
    se = means[:, 3:5].std(0, ddof=1) / np.sqrt(BLOCKS)
    return {"sp": cmd[w].mean(0), "sd": np.hypot(se, FLOOR), "t": float(t[i]), "se": se}


def add_hold(homing, eq: dict) -> None:
    """The hold's equilibrium as a homing row: the plate stood level at its setpoint."""
    homing.add_tilt(eq["sp"], np.zeros(2), float(np.radians(eq["sd"].max())))
