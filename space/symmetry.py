"""The machine's symmetry: the legs sit 3-fold about
the plate's axis (rotation by 120°: legs 0→2→4 and 1→3→5) and in mirror
pairs across x = 0 (0↔1, 2↔5, 3↔4). The poses and cranks of one are the
poses and cranks of another, so a pose the search found for one leg is a
start for the others (space/reseed.py: the extremes are local optima; a task
that stalls where its image under a symmetry did not is started from that
image). The CAD is symmetric only to within millimetres (motor blocks, end
plates), so an image is a seed to walk, never a certified pose.

A symmetry g maps a pose to g.pose(p); leg i's crank angle there is g.crank
× the angle of the leg g.leg maps onto i at p (crank_at; g.crank per leg).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from kin.crank import euler_of
from .legkin import pose_T
from core.angle import DEG
from core.rot import rot

MIRROR = np.diag([-1.0, 1.0, 1.0])
AXIS_TOL = (
    0.5,
    4.7e-6,
)  # mm off the line, 1 − |cos| (0.18°: 0.5 mm at the crank pivot, 163 mm along the axis): a leg's crank axis maps onto another's (the CAD: 7e-9 mm)
CENTER_TOL = 0.5  # mm: the plate center off the machine's axis moves an image's translation by at most this


@dataclass(frozen=True)
class Symmetry:
    name: str
    Q: np.ndarray
    center: np.ndarray
    leg: tuple  # leg j's crank axis maps onto leg leg[j]'s
    crank: tuple  # per leg j: its angle's sign at the image, sign(Q·dir_j · dir_leg[j]) · det Q

    def pose(self, pose) -> list:
        pose = np.asarray(pose, float)
        R = pose_T(pose, self.center)[0]
        return [*(self.Q @ pose[:3]), *euler_of(self.Q @ R @ self.Q.T)]


def symmetries(rig: dict, log=print) -> list[Symmetry]:
    """At most six symmetries (identity first), each a permutation of the legs by
    their crank axes, all derived from rig JSON. A symmetry the rig does not
    have to within AXIS_TOL and CENTER_TOL (a CAD that is not three-fold or
    mirror-symmetric) is left out, and said: its images are only seeds and
    a widening of the crank envelope, so the search goes on without them."""
    center = np.array(rig["platform"]["center"], float)
    axes = [(np.array(g["joints"][0]["point"], float), np.array(g["joints"][0]["dir"], float)) for g in rig["legs"]]
    axes = [(p, d / np.linalg.norm(d)) for p, d in axes]
    out = []
    for mirror in (False, True):
        for k in range(3):
            Q = rot(np.array([0.0, 0, 1]), k * 120 * DEG) @ (MIRROR if mirror else np.eye(3))
            name, why, leg, crank = f"{'mirror ' if mirror else ''}{k * 120}°", None, [], []
            if np.abs(Q @ center - center).max() > CENTER_TOL:
                why = f"the plate center {np.round(center, 3).tolist()} is off the machine's axis"
            for p, d in axes:
                p, d = Q @ p, Q @ d  # the axis is a line: either way along it
                off = [(np.linalg.norm(np.cross(p - b, w)), 1 - abs(d @ w)) for b, w in axes]
                # by direction first (the CAD's six are 30° apart): the lines all lie in one
                # plane and cross, so by distance alone a leg 2 mm off reads 1.5 mm off another
                j = min(
                    range(len(axes)),
                    key=lambda n: (False, off[n][0]) if off[n][1] <= AXIS_TOL[1] else (True, off[n][1]),
                )  # none along it: the least turned
                if off[j][1] > AXIS_TOL[1]:
                    why = (
                        why
                        or f"leg {len(leg)}'s crank axis turns {np.degrees(np.arccos(1 - off[j][1])):.1f}° off any leg's"
                    )
                elif off[j][0] > AXIS_TOL[0]:
                    why = why or f"leg {len(leg)}'s crank axis lands {off[j][0]:.2f} mm off leg {j}'s"
                leg.append(j)
                crank.append(int(np.sign(d @ axes[j][1]) * round(np.linalg.det(Q))))
            if not why and sorted(leg) != list(range(len(axes))):
                why = f"the crank axes map onto {leg}, not a permutation"
            if why:
                if not (k == 0 and not mirror):
                    log(f"symmetry {name} left out: {why}")
                    continue
                raise ValueError(f"the identity does not map the legs onto themselves ({why}): rig.json is broken")
            out.append(Symmetry(name, Q, center, tuple(leg), tuple(crank)))
    return out


def crank_at(g: Symmetry, q, i: int) -> float:
    """Leg i's crank angle (deg) at g's image of a pose where leg j has q[j]."""
    j = g.leg.index(i)
    return g.crank[j] * q[j]
