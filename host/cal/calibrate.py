"""The homing calibration: Balance holds at several bases → the encoders' zero error → the trim the host keeps.

`BASES`: where the ball is held (mm, deg; level tilt, the other four spread over the motion space: x, y, z, yaw move
how the zero error shows as a tilt, which is what lets tilt alone fix all six crank offsets: docs/bringup.md §2).
Each hold gives one host/cal/levelhold.py equilibrium; `solve` turns them into `Cal` (host/cal/homing.py), whose `zero` is
what `Host.cal` takes (host/session/host.py: the trim it keeps, under the level estimator's) and whose `cov` says what is
left. `check` is the acceptance: the plate's residual pose over test setpoints, from the model.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from core import durable
from kin.crank import CrankIK
from space.scene import home_pose

from host.cal import levelhold as level
from .homing import Homing

# the motion space's home (its one owner: space/, `npm run space`): where the twin rests and every pose set below is laid out about.
# It was z 30 when the sets were designed (by the design tool removed in 3417ee79); a later space moved it (z 32.5, 11-29) and a copy of the old number made
# every script refused (host/served/realscripts.py: "the twin's home is not the stream's"). The sets are offsets: each run certifies them.
HOME = home_pose()


def _at(*d) -> np.ndarray:
    return HOME + np.array(list(d) + [0.0] * (6 - len(d)))


PLAN = (
    _at(0, -15, 40),
    _at(0, 30, 5),
    _at(-30, 30, 20, 0, 0, 20),
    _at(-30, -30, 20),
    _at(-30, 30, 20, 0, 0, -20),
    _at(30, -30, -10, 0, 0, -20),
    _at(30, -30, 20, 0, 0, 20),
    _at(30, 30, 20, 0, 0, -20),
    _at(30, -30, 5, 0, 0, 20),
    _at(30, -30, 20, 0, 0, -20),
    _at(-30, -30, 20, 0, 0, 20),
    _at(30, 30, 20, 0, 0, 20),
    _at(-30, -30, 20, 0, 0, -20),
    _at(-30, 30, 5, 0, 0, 20),
)
# the bring-up default: 14 distinct bases, greedy A-optimal over the *certified* grid x, y ∈ {-30, -15, 0, 15, 30}, z ∈ {-25, -10, 5,
# 20, 40}, yaw ∈ {-20, 0, 20} (the design tool, removed in 3417ee79: 315 of 375 are inside the motion space with its error ball; the corners of the
# space, where the zero error shows most). A prefix is the best that many (home only 63; 5: 0.81; 7: 0.34; 14: 0.13 in the
# study's mm-equivalent trace), a base once: a repeat would repeat its placement bias, not average it.
BASES = PLAN[:7]
_PB12 = np.array([[1, 1, -1, 1, 1, 1, -1, -1, -1, 1, -1]])  # Plackett–Burman 12 runs: the cyclic shifts of this row and an all-low run
_PB12 = np.vstack([np.roll(_PB12[0], k) for k in range(11)] + [-np.ones(11, int)])[:, :6]
_LEVEL = np.array(
    [17.5, 17.5, 19.25, 4.2, 4.2, 10.5]
)  # ± about the centre: x, y mm, z mm, roll, pitch, yaw deg (0.7 of the box's: the corners at 1.0 leave the certified space)
SPREAD = tuple(HOME + np.array([0, 0, 7.5, 0, 0, 0]) + row * _LEVEL for row in _PB12)  # a designed set over the task box (every factor balanced)
HOLD_S = level.START + level.WINDOW  # s of Balance a base needs after the ball's release
TESTS = (HOME, _at(25), _at(0, -25, 0, 0, 0, 12), _at(0, 0, 20, 8, -6, 10), _at(-15, 15, -20, -10, 8, -12))
CAM_POSES = (
    HOME,
    *BASES,
    *TESTS[1:],
    *SPREAD,
)  # 24 poses (TESTS[0] is HOME) the camera extrinsics (host/cal/extrinsics.py) are fitted at (docs/bringup.md §4.1)


@dataclass
class Cal:
    zero: np.ndarray  # (6,) crank rad: Host.cal
    cov: np.ndarray  # (6, 6)
    n: int  # holds used

    def save(self, path) -> None:
        durable.replace_file(Path(path), json.dumps({"zero": self.zero.tolist(), "cov": self.cov.tolist(), "n": self.n}).encode("utf-8"))

    @classmethod
    def load(cls, path) -> Cal:
        d = json.loads(Path(path).read_text())
        return cls(np.array(d["zero"]), np.array(d["cov"]), d["n"])


def solve(ik: CrankIK, holds: list[dict]) -> Cal:
    """From the holds' equilibria (host/cal/levelhold.py `equilibrium` dicts)."""
    h = Homing(ik)
    for eq in holds:
        level.add_hold(h, eq)
    z, cov = h.solve()
    return Cal(z, cov, len(holds))


def check(ik: CrankIK, cal: Cal, tests=TESTS) -> dict:
    """What the calibration leaves, 1σ from its covariance over the test setpoints: pose (mm, deg) and tilt (deg)."""
    h = Homing(ik)
    pose = np.array([h.residual_pose(sp, cal.zero, cal.cov) for sp in tests])
    tilt = np.array([h.residual_tilt(sp, cal.zero, cal.cov) for sp in tests])
    return {"pos_mm": float(pose[:, :3].max()), "rpy_deg": float(pose[:, 3:].max()), "tilt_deg": float(tilt.max())}
