"""Level from a ball held at rest: the setpoint at which the plate stands level.

The Balance mode (host/session/modes.py) holds the ball still by tilting the plate, and its integral takes out whatever
the filter's bias has not learned yet (control/balancer.py): a ball at rest on a plate means the plate is level
(to the rolling friction's dead band), whatever the encoders' zero error made of the setpoint. So the mean setpoint
of a hold, once the ball is held, IS a pose at which the true tilt is 0: one `tilt` row of host/cal/homing.py, read
from the host's own log (t from the ball's release, setpoint, the filter's ball estimate): the same on the sim's
and the real machine's.

The window is [START, START + WINDOW] s after the release: the sim's plate is within 0.03° of level from ~1 s on
(docs/bringup.md §2), so waiting for a stricter "settled" only costs time. It is accepted only if the ball was
held there (the filter's speed under SPEED, its position within RADIUS of the window's mean, no gaps): else the
hold is run longer or again. The mean's own error is read off the window's blocks (their scatter) and the dead
band (FLOOR, ASSUMED until measured on the real ball: §2) is added in quadrature.
"""

from __future__ import annotations

import numpy as np

BALL = "golf"  # the ball the method needs (hw/ball.py): a ball at rest says level only within atan(breakaway resistance / radius):
# golf 0.05°; the bench's tennis ball 2.4° (REAL 12-12, a lower bound), with which the holds cannot find the zeros (#896)
START = 1.0  # s after the release the window opens
WINDOW = 1.0  # s it is averaged over
SPEED = 40.0  # mm/s: the filter's ball speed (rms over the window) under which the ball is held
RADIUS = 15.0  # mm: and its position within this of the window's mean
BLOCKS = 4
FLOOR = 0.03  # deg: the tilt the ball's rolling resistance hides (sim: 2e-5 m rolling length / 21 mm radius = 0.054° as a
# dead band, so a hold ends within ~0.03° of level; ASSUMED for the real ball until §2's measurement)


def equilibrium(t, cmd, est_pos, est_vel, start: float = START, window: float = WINDOW) -> dict | None:
    """The window's mean setpoint (mm, deg) and its tilt error (deg, per axis); None if the ball was not held
    over the whole window (or the log does not reach it)."""
    t, cmd = np.asarray(t), np.asarray(cmd)
    w = (t >= start) & (t < start + window)
    if t[-1] < start + window - 1e-9 or w.sum() < BLOCKS * 4:
        return None
    p, v = np.asarray(est_pos)[w], np.asarray(est_vel)[w]
    if not (np.isfinite(p).all() and np.isfinite(v).all()):
        return None
    if np.sqrt((v**2).sum(1).mean()) > SPEED or np.hypot(*(p - p.mean(0)).T).max() > RADIUS:
        return None
    means = np.array([b.mean(0) for b in np.array_split(cmd[w], BLOCKS)])
    se = means[:, 3:5].std(0, ddof=1) / np.sqrt(BLOCKS)
    return {"sp": cmd[w].mean(0), "se": se, "sd": np.hypot(se, FLOOR), "t": float(start + window)}


def add_hold(homing, eq: dict) -> None:
    """The hold's equilibrium as a homing row: the plate stood level at its setpoint."""
    homing.add_tilt(eq["sp"], np.zeros(2), float(np.radians(eq["sd"].max())))
