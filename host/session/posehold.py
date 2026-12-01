"""The pose-hold script (the recorders' camera stage): the plate taken through a list of poses about home (mm, deg), each
reached by a min-jerk move of `move` s and held for `dwell` s, so a recording has a still stretch per pose.

It is a `Script` (host/session/scripts.py) about home, the same form host/served/realscripts.py's excite is: the real hub certifies a script the same
way, and the simulated one runs it as the host's Follow. `windows` says where each dwell is in script time, so a recording can mark the
frames of each hold. Not wired into the hub's script registry here: its parameters are a list of poses, which `realscripts.params` does
not read yet."""

from __future__ import annotations

import numpy as np

from host.rules.scriptmath import Script
from core.profile import smoothstep

MIN_MOVE = 0.5  # s: a move this short is a step to the drives
MIN_DWELL = 0.5  # s: a still stretch this short cannot be measured (the frames of a hold need ~0.5 s)


def pose_hold(poses, dwell: float, move: float) -> Script:
    """The script through `poses` ((n, 6) mm and deg about home), a min-jerk `move` s to each and `dwell` s held there. ValueError: bad input."""
    P = np.asarray(poses, float)
    if P.ndim != 2 or P.shape[1] != 6 or not len(P):
        raise ValueError(f"pose_hold: poses: (n, 6) mm and deg about home, not shape {P.shape}")
    if not np.isfinite(P).all():
        raise ValueError("pose_hold: poses: finite numbers")
    if move < MIN_MOVE:
        raise ValueError(f"pose_hold move {move!r}: want at least {MIN_MOVE:g} s")
    if dwell < MIN_DWELL:
        raise ValueError(f"pose_hold dwell {dwell!r}: want at least {MIN_DWELL:g} s")
    seg, home = move + dwell, np.zeros(6)

    def trajectory(t: float) -> np.ndarray:
        k = min(int(t // seg), len(P) - 1)  # the pose this time is for (the last one is held after the end)
        prev = P[k - 1] if k else home
        return prev + (P[k] - prev) * smoothstep((t - k * seg) / move)
    return Script(f"Pose hold, {len(P)} poses, {dwell:g} s each", trajectory, len(P) * seg)


def windows(n: int, dwell: float, move: float) -> list[tuple[float, float]]:
    """(start, end) s in script time of each pose's dwell: after its move, before the next one starts."""
    seg = move + dwell
    return [(k * seg + move, (k + 1) * seg) for k in range(n)]
