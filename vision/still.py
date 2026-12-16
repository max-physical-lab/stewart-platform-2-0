"""What stays put while the plate moves under it is not on the plate (#630, #638): a ball resting there would ride it. Only that proves a
ball-like outline is the room's (a lamp, a ring behind the see-through plate). The plate's tilt alone does not: the balancer turns the plate
about a point just above the ball (control/balancer.py `pivot`), so a ball stuck under a tilted plate barely moves in the image (1 px/deg)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from hw.ball import BALLS

from .detect import STILL_PX

if TYPE_CHECKING:
    from hw.camera import Camera

STILL_S = 1.0  # s the outline has stood still
# A rolling ball lags a moving plate: it moves k/(1+k) of the ride a stuck one would. The configured ball is not taken on trust (the detector
# accepts any), so the ride is long enough for the ball that lags most (golf: 0.29) to have moved over STILL_PX, with 10 % to spare.
K_MIN = min(b.k for b in BALLS.values())
RIDE_PX = 1.1 * STILL_PX * (1 + K_MIN) / K_MIN  # 11.6 px: a ball there would have moved this far in the image
GAP_S = 0.25  # s between two looks: after a longer one nothing is known of what happened in between
JUMP_PX = 10.0  # the predicted ride's largest step between frames: more is the pose belief jumping (a relabel, a lost pose found), not the plate


class Still:
    def __init__(self, cam: Camera, radius_mm: float):
        self.cam, self.radius = cam, radius_mm
        self.at: tuple[float, np.ndarray, np.ndarray] | None = (
            None  # (t, px, the plate point a ball there would be) since it has stood still
        )
        self.ride, self.was = (
            0.0,
            np.zeros(2),
        )  # px: the farthest that point has moved in the image since, and where it was last
        self.t = -np.inf  # the last look

    def look(self, t: float, px: np.ndarray | None, R: np.ndarray, x: np.ndarray) -> np.ndarray | None:
        """The outline seen at `px` (model px) exposed at `t`, the plate at (R, x) then. Its spot once it is proven the room's."""
        gap, self.t = t - self.t, t
        if gap > GAP_S:
            self.at = None
        if px is None:
            self.at = None
            return None
        px = np.asarray(px, float)
        if self.at is not None and np.hypot(*(px - self.at[1])) <= STILL_PX:
            t0, px0, on_plate = self.at
            now = self.cam.project(x + R @ on_plate, R)
            if np.hypot(*(now - self.was)) <= JUMP_PX:
                self.was, self.ride = now, max(self.ride, float(np.hypot(*(now - px0))))
                if t - t0 < STILL_S or self.ride < RIDE_PX:
                    return None
                self.at = None
                return px0
        self.at = (t, px, self.cam.backproject(px, R, x, self.radius))
        self.ride, self.was = 0.0, px
        return None
