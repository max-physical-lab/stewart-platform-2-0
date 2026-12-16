"""The waypoints script (host/routines/generators/waypoints.py plays it; the recorders' camera and leg-mapping stages are waypoints routines): the plate taken
through a list of poses about home (mm, deg), each reached by a smoothstep move (3u²−2u³) of `move` s and held for `dwell` s, so a recording has a still stretch per pose.
`windows` says where each dwell is in script time, so a recording can mark the frames of each hold."""

from __future__ import annotations

import numpy as np

from host.rules.scriptmath import Script
from core.profile import smoothstep

MIN_MOVE = 0.5  # s: a move this short is a step to the drives


def waypoints(poses, moves, dwells) -> Script:
    """The script through `poses` ((n, 6) mm and deg about home): to pose k a smoothstep move (3u²−2u³) of `moves[k]` s, then `dwells[k]` s held there
    (the last pose is held after the end too). It starts at home. ValueError: bad input."""
    P, mv, dw = np.asarray(poses, float), np.asarray(moves, float), np.asarray(dwells, float)
    if P.ndim != 2 or P.shape[1] != 6 or not len(P):
        raise ValueError(f"waypoints: poses: (n, 6) mm and deg about home, not shape {P.shape}")
    if mv.shape != (len(P),) or dw.shape != (len(P),):
        raise ValueError(
            f"waypoints: a move and a dwell for each of the {len(P)} poses, not shapes {mv.shape} and {dw.shape}"
        )
    if not (np.isfinite(P).all() and np.isfinite(mv).all() and np.isfinite(dw).all()):
        raise ValueError("waypoints: poses, moves and dwells: finite numbers")
    if (mv < MIN_MOVE).any():
        raise ValueError(f"waypoints moves {mv.tolist()!r}: each at least {MIN_MOVE:g} s")
    if (dw < 0).any():
        raise ValueError(f"waypoints dwells {dw.tolist()!r}: each at least 0 s")
    seg = mv + dw
    starts = np.concatenate(([0.0], np.cumsum(seg)))[:-1]  # where each pose's move starts
    home = np.zeros(6)

    def trajectory(t: float) -> np.ndarray:
        k = min(
            max(int(np.searchsorted(starts, t, side="right")) - 1, 0), len(P) - 1
        )  # the pose this time is for (the last is held after the end)
        prev = P[k - 1] if k else home
        return prev + (P[k] - prev) * smoothstep((t - starts[k]) / mv[k])

    return Script(f"Waypoints, {len(P)} poses, {float(seg.sum()):g} s", trajectory, float(seg.sum()))


def windows(n: int, dwell: float, move: float) -> list[tuple[float, float]]:
    """(start, end) s in script time of each pose's dwell: after its move, before the next one starts."""
    seg = move + dwell
    return [(k * seg + move, (k + 1) * seg) for k in range(n)]
