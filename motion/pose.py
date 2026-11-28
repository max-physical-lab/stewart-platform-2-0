"""Platform poses (x, y, z mm, roll, pitch, yaw deg; space/platform.py's, about pose 0) -> each leg's θ (the legs daemon's).

The poses are solved in order by the one IK (space/platform.py Platform.solve: it walks from the last pose, so no leg changes
branch between samples). A pose the legs cannot reach is an error (the machine cannot be there); nothing else is checked."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from host import paths
from host.legs.safety import q_th
from space.platform import Platform


def home_pose() -> np.ndarray:
    """The rest pose the motion space chose (motion_space.json home.pose): the default centre of a pose motion."""
    return np.asarray(json.loads((paths.rig_json().parent / "motion_space.json").read_text())["home"]["pose"], float)


class PoseMap:
    def __init__(self, rig: dict):
        self.P = Platform(rig)

    @classmethod
    def load(cls, rig: Path | None = None) -> PoseMap:
        return cls(json.loads(Path(rig or paths.rig_json()).read_text()))

    def theta(self, poses: np.ndarray) -> np.ndarray:
        """(n, 6) poses -> (n, 6) θ, solved in order from pose 0. ValueError at the first pose out of reach."""
        P, out = self.P, np.empty((len(poses), 6))
        P.reset()
        for n, p in enumerate(np.asarray(poses, float)):
            r = P.solve(p)
            if not r.ok:
                bad = np.flatnonzero(~r.legs_ok).tolist()
                raise ValueError(f"pose {n} {np.round(p, 2).tolist()} out of reach (legs {bad}{', a branch jump' if r.jump.any() else ''})")
            q = np.degrees(np.angle(np.exp(1j * (r.q[:, 0] - P.home_q[:, 0]))))
            out[n] = [q_th(i, q[i]) for i in range(6)]
        return out
