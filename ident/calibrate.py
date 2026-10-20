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


BASES = (HOME, _at(25, 0, 0, 0, 0, 10), _at(-25, 0, 0, 0, 0, -10), _at(0, 25, 15), _at(0, -25, -15),
         _at(0, 0, 30, 0, 0, 15), _at(0, 0, -25, 0, 0, -15))
FAST = (0, 1, 2, 3, 4)  # the five that do most of the work (docs/bringup.md §2)
HOLD_S = level.START + level.WINDOW  # s of Balance a base needs after the ball's release
TESTS = (HOME, _at(25), _at(0, -25, 0, 0, 0, 12), _at(0, 0, 20, 8, -6, 10), _at(-15, 15, -20, -10, 8, -12))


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
