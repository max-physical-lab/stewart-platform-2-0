"""CameraPose: the plate's pose the camera saw last, as the host's own view of it (one holder, one owner).

A source sets it: the vision stream's still (host/camera/visionstream.py, the judge child's plate pose from VisionBoard.estimate, the
board model's own estimator via `plate_pose` below), or any injected source with the same `set(pose, t)`. The host reads it with
`fresh(now)`: a pose older than MAX_AGE is not used, so a plate that has moved since the still is never taken for where it is now.

    pose  (6,)  mm and deg, the plate's pose in the host's frame (kin/crank.py: the FK output's own units)
    t           the host time of the still's exposure (link s, the host's clock)
"""

from __future__ import annotations

import math
import threading

import numpy as np

MAX_AGE = 0.5  # s: a still's pose is the plate's for this long; the camd stream gives ~10 still a second, so this is a few of them,
# and the plate moves a few mm in it at the speeds a move runs at (a pose older than this is the plate's past, not its place)


class CameraPose:
    def __init__(self) -> None:
        self._lock = (
            threading.Lock()
        )  # written by the vision stream's thread, read by the host's tick: one pose and its time, together
        self._pose: np.ndarray | None = None
        self._t = -math.inf

    def set(self, pose, t: float) -> None:
        """The camera's pose of the plate at host time t (the exposure's)."""
        pose = np.asarray(pose, float).copy()
        with self._lock:
            self._pose, self._t = pose, float(t)

    def fresh(self, now: float) -> np.ndarray | None:
        """A copy of the pose if it is at most MAX_AGE old at `now`, else None (nothing seen, or too old)."""
        with self._lock:
            pose, t = self._pose, self._t
        if pose is None or not 0.0 <= now - t <= MAX_AGE:
            return None
        return pose.copy()

    def age(self, now: float) -> float | None:
        with self._lock:
            pose, t = self._pose, self._t
        return None if pose is None else now - t


def plate_pose(board, params: dict, obs, guess=None) -> np.ndarray:
    """The plate's pose (mm, deg) from one still: host/sense/board.py VisionBoard.estimate, the board model's own estimator, with the
    fitted `params` (its parameter blocks). Raises NotPlaceable where the still does not fix the pose (too few corners)."""
    pose, _cov = board.estimate(obs, params, guess)
    return np.asarray(pose, float)
