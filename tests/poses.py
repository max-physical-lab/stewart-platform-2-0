"""The poses the tests are laid out about: HOME, the built motion space's home (space/scene.py home_pose, its owner), and CAM_POSES,
the 24 certified poses the board-calibration tests show the camera. The sets are offsets from HOME: each run certifies them."""

from __future__ import annotations

import numpy as np

from space.scene import home_pose

HOME = home_pose()


def _at(*d) -> np.ndarray:
    return HOME + np.array(list(d) + [0.0] * (6 - len(d)))


# the seven bases of the board calibration's pose set (CAM_POSES below): greedy A-optimal over the *certified* grid x, y ∈ {-30, -15, 0, 15, 30}, z ∈ {-25, -10, 5,
# 20, 40}, yaw ∈ {-20, 0, 20} (the design tool, removed in 3417ee79: 315 of 375 are inside the motion space with its error ball; the corners of the
# space, where a zero error shows most), a base once.
BASES = (
    _at(0, -15, 40),
    _at(0, 30, 5),
    _at(-30, 30, 20, 0, 0, 20),
    _at(-30, -30, 20),
    _at(-30, 30, 20, 0, 0, -20),
    _at(30, -30, -10, 0, 0, -20),
    _at(30, -30, 20, 0, 0, 20),
)
_PB12 = np.array(
    [[1, 1, -1, 1, 1, 1, -1, -1, -1, 1, -1]]
)  # Plackett–Burman 12 runs: the cyclic shifts of this row and an all-low run
_PB12 = np.vstack([np.roll(_PB12[0], k) for k in range(11)] + [-np.ones(11, int)])[:, :6]
_LEVEL = np.array(
    [17.5, 17.5, 19.25, 4.2, 4.2, 10.5]
)  # ± about the centre: x, y mm, z mm, roll, pitch, yaw deg (0.7 of the box's: the corners at 1.0 leave the certified space)
SPREAD = tuple(
    HOME + np.array([0, 0, 7.5, 0, 0, 0]) + row * _LEVEL for row in _PB12
)  # a designed set over the task box (every factor balanced)
TESTS = (HOME, _at(25), _at(0, -25, 0, 0, 0, 12), _at(0, 0, 20, 8, -6, 10), _at(-15, 15, -20, -10, 8, -12))
CAM_POSES = (
    HOME,
    *BASES,
    *TESTS[1:],
    *SPREAD,
)  # 24 poses (TESTS[0] is HOME)
