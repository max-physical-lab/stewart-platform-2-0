"""A hold at a chosen height: the plate rises (or settles) to rest at `z_goal` before the ball comes down to it (docs/catching-frontier.md §4,
"heave depth"). The certified tilt falls with depth (catching/coheave.py), and the cushion after a touch leaves the plate low for the next
contact; oracle.try_hold waits where the plate came to rest. `hold_at(z)` makes catching/plan.py replan offer only this hold, for
catching/coheave.py's second plan of a replan (module state, like catching/intercept.py heave_in: the host's planning is one thread)."""

from __future__ import annotations

import copy
from contextlib import contextmanager

import numpy as np

from .oracle import starts, within
from .traj import Path

T_RISE = np.arange(0.04, 0.40, 0.01)  # s: the durations of the move to the height tried, shortest first
GOAL: list[float | None] = [None]  # the height replan offers (None: its usual dock, touch, hold)


@contextmanager
def hold_at(z: float):
    if GOAL[0] is not None:
        raise RuntimeError("hold_at inside hold_at")
    GOAL[0] = z
    try:
        yield
    finally:
        GOAL[0] = None


def try_hold_at(path: Path, t, zb, z_goal: float, rest: Path | None = None) -> dict | None:
    """The first start (oracle.starts) from which the plate reaches rest at z_goal (above where it is) within the limits, the ball above it
    all the way and at least STRIKE_T from it when it comes to rest, with the shortest move that does; appended to `path`. The hold's
    event: when the ball comes down to z_goal."""
    from .plan import STRIKE_T  # (plan.py imports this module)

    for p0 in starts(path, t[-1], rest):
        if z_goal <= p0.state[0] + 1e-6:  # at or above it already: the usual hold
            continue
        for T in T_RISE:
            cand = copy.deepcopy(p0)
            cand.to(p0.t + float(T), (z_goal, 0.0, 0.0))
            hit = np.flatnonzero((zb <= z_goal) & (t > cand.t))
            if not hit.size or t[hit[0]] - cand.t < STRIKE_T:
                break  # a longer move only arrives later
            if not within(cand, p0.t):
                continue
            ts, (zs, _, _) = cand.span(p0.t)
            if bool((np.interp(ts, t, zb, right=np.inf) > zs).all()):
                path.segs, path.state, path.t = cand.segs, cand.state, cand.t
                return {"t": float(t[hit[0]]), "z": float(z_goal)}
    return None
