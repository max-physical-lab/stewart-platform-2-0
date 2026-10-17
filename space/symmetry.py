"""The machine's symmetry (web/motion/symmetry.js): the legs sit 3-fold about
the plate's axis (rotation by 120°: legs 0→2→4 and 1→3→5) and in mirror
pairs across x = 0 (0↔1, 2↔5, 3↔4). The poses and cranks of one are the
poses and cranks of another, so a pose the search found for one leg is a
start for the others (space/reseed.py: the extremes are local optima; a task
that stalls where its image under a symmetry did not is started from that
image). The CAD is symmetric only to within millimetres (motor blocks, end
plates), so an image is a seed to walk, never a certified pose.

A symmetry g maps a pose to g.pose(p); leg i's crank angle there is g.crank
× the angle of the leg g.leg maps back to i at p (crank_at).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .kin import DEG, euler_of, pose_T, rot

MIRROR = np.diag([-1.0, 1.0, 1.0])


@dataclass(frozen=True)
class Symmetry:
    name: str
    Q: np.ndarray
    center: np.ndarray
    leg: tuple  # leg i's axis maps onto leg leg[i]'s
    crank: int  # +1, or −1 under a mirror

    def pose(self, pose) -> list:
        pose = np.asarray(pose, float)
        R = pose_T(pose, self.center)[0]
        return [*(self.Q @ pose[:3]), *euler_of(self.Q @ R @ self.Q.T)]


def symmetries(rig: dict) -> list[Symmetry]:
    """The six symmetries (identity first), each a permutation of the legs by their crank axes."""
    center = np.array(rig["platform"]["center"], float)
    axes = [(np.array(g["joints"][0]["point"], float), np.array(g["joints"][0]["dir"], float)) for g in rig["legs"]]
    out = []
    for mirror in (False, True):
        for k in range(3):
            Q = rot(np.array([0.0, 0, 1]), k * 120 * DEG) @ (MIRROR if mirror else np.eye(3))
            name = f"{'mirror ' if mirror else ''}{k * 120}°"
            if np.abs(Q @ center - center).max() > 1e-6:  # mm: its effect on an image is at most this
                raise ValueError(f"symmetry {name}: the plate center {center} is off the machine's axis")
            leg = []
            for p, d in axes:
                p, d = Q @ p, Q @ d  # the axis is a line: either way along it
                j = [n for n, (b, w) in enumerate(axes)
                     if np.linalg.norm(np.cross(p - b, w)) < 1e-3 and abs(abs(d @ w) - 1) < 1e-6]
                if len(j) != 1:
                    raise ValueError(f"symmetry {name}: a leg's crank axis does not map onto one leg's")
                leg.append(j[0])
            out.append(Symmetry(name, Q, center, tuple(leg), -1 if mirror else 1))
    return out


def crank_at(g: Symmetry, q, i: int) -> float:
    """Leg i's crank angle (deg) at g's image of a pose where leg j has q[j]."""
    return g.crank * q[g.leg.index(i)]
