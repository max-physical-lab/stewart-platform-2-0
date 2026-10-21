"""The homing calibration: Balance holds at several bases → the encoders' zero error → the trim the host keeps.

`BASES`: where the ball is held (mm, deg; level tilt, the other four spread over the motion space: x, y, z, yaw move
how the zero error shows as a tilt, which is what lets tilt alone fix all six crank offsets: docs/bringup.md §2).
Each hold gives one ident/level.py equilibrium; `solve` turns them into `Cal` (ident/homing.py), whose `zero` is
what `Host.cal` takes (host/host.py: the trim it keeps, under the level estimator's) and whose `cov` says what is
left. `check` is the acceptance: the plate's residual pose over test setpoints, from the model.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from balance.kin import CrankIK

from . import level
from .homing import Homing

HOME = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])  # motion_space.json home


def _at(*d) -> np.ndarray:
    return HOME + np.array(list(d) + [0.0] * (6 - len(d)))


BASES = (_at(0, 0, 40), _at(-30, -30), _at(30, 30, -25, 0, 0, 20), _at(30, 30, 40), _at(-30, 0, 40, 0, 0, 20),
         _at(-30, -30, 0, 0, 0, -20), _at(30, 30, 0, 0, 0, -20))
# greedy A-optimal over x, y ∈ {-30, 0, 30}, z ∈ {-25, 0, 40}, yaw ∈ {-20, 0, 20} (ident/_study_design.py): the corners
# of the space, where the zero error shows most; a prefix is the best that many (home only: 63, first 5: 0.67, 7: 0.36
# in the study's mm-equivalent trace; the earlier hand-picked 5 / 7: 2.67 / 1.87)
FAST = (0, 1, 2, 3, 4)  # the first five do most of the work (docs/bringup.md §2)
PLAN = BASES * 2  # the bring-up default: the seven bases twice, 14 holds (per-crank zero 0.112° rms against 0.156°: Catch's pingpong half-tolerance, docs/bringup.md §2)
_g = np.random.default_rng(7)  # 12 poses spread over the task box (fixed): the camera fit's pose noise averages down with the count
SPREAD = tuple(HOME + np.r_[_g.uniform(-25, 25, 2), _g.uniform(-20, 35), _g.uniform(-6, 6, 2), _g.uniform(-15, 15)] for _ in range(12))
HOLD_S = level.START + level.WINDOW  # s of Balance a base needs after the ball's release
TESTS = (HOME, _at(25), _at(0, -25, 0, 0, 0, 12), _at(0, 0, 20, 8, -6, 10), _at(-15, 15, -20, -10, 8, -12))
CAM_POSES = (HOME, *BASES, *TESTS, *SPREAD)  # 26 poses the camera extrinsics (ident/extrinsics.py) are fitted at (docs/bringup.md §4.1)


@dataclass
class Cal:
    zero: np.ndarray  # (6,) crank rad: Host.cal
    cov: np.ndarray  # (6, 6)
    n: int  # holds used

    def save(self, path) -> None:
        Path(path).write_text(json.dumps({"zero": self.zero.tolist(), "cov": self.cov.tolist(), "n": self.n}))

    @classmethod
    def load(cls, path) -> Cal:
        d = json.loads(Path(path).read_text())
        return cls(np.array(d["zero"]), np.array(d["cov"]), d["n"])


def solve(ik: CrankIK, holds: list[dict]) -> Cal:
    """From the holds' equilibria (ident/level.py `equilibrium` dicts)."""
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
