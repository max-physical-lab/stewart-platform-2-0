"""The mechanism as identified: each leg's 11 geometric deviations from the rig (CAD), and the CrankIK they make.

leg i: pivot dx dy dz (mm), the crank axis tilted about e1 and about e2 (rad), the crank's zero z (rad), crank length dc, rod
length dL (mm), the plate joint dx dy dz (mm). An encoder reading q is the crank at q + z (CAD's angle): `ik_of` turns each crank's
e1, e2 by z about its axis, so the CrankIK it makes reads and gives encoder angles (FK(q), IK(pose)), the host's frame.

Identifiability (12-01, the real rig's geometry, a camera seeing the full pose): of the 66 and the camera's 6, a board's 4,
9 combinations are frames (the base with the camera, the plate's in-plane placement with the board) and 1 the overall scale; the
rest are identified from ~40 poses spread over the certified space (sim: the camera-implied crank angle to 0.025 deg held out,
against 0.2 deg rms, 0.7-1.3 deg worst for zeros or rods alone). A prior on each entry settles the frames; holding the camera
(permanent once fitted) fixes the base's.
"""

from __future__ import annotations

import copy

import numpy as np

from core.rot import rotvec

from .crank import CrankIK

NAMES = ("px", "py", "pz", "a1", "a2", "z", "c", "L", "ux", "uy", "uz")
NL = len(NAMES)
SD = np.array([1.0, 1.0, 1.0, np.radians(1.0), np.radians(1.0), np.radians(5.0), 0.5, 1.0, 1.0, 1.0, 1.0])  # the prior: machining


def index(leg: int, name: str) -> int:
    return leg * NL + NAMES.index(name)


def ik_of(ik0: CrankIK, d) -> CrankIK:
    """A CrankIK with the deviations d (6 x 11, or 66) applied to `ik0`'s legs (the numba kernels read `_K`)."""
    d = np.asarray(d, float).reshape(ik0.n, NL)
    ik = copy.copy(ik0)
    w, e1, e2 = ik0.w.copy(), ik0.e1.copy(), ik0.e2.copy()
    for i in range(ik0.n):
        if d[i, 3] or d[i, 4]:
            R = rotvec(d[i, 3] * ik0.e1[i] + d[i, 4] * ik0.e2[i])
            w[i], e1[i], e2[i] = R @ w[i], R @ e1[i], R @ e2[i]
        if d[i, 5]:  # the zero: CAD's crank angle q + z is the encoders' q along e1' = e1 cos z + e2 sin z (e2' = w x e1')
            cz, sz = np.cos(d[i, 5]), np.sin(d[i, 5])
            e1[i], e2[i] = cz * e1[i] + sz * e2[i], cz * e2[i] - sz * e1[i]
    ik.w, ik.e1, ik.e2 = w, e1, e2
    ik.pivot = ik0.pivot + d[:, 0:3]
    ik.c = ik0.c + d[:, 6]
    ik.rod = ik0.rod + d[:, 7]
    ik.upper = ik0.upper + d[:, 8:11]
    ik._K = np.ascontiguousarray(np.column_stack([ik.upper, ik.pivot, ik.e1, ik.e2, ik.c, ik.rod]))
    ik._fk_J, ik._fold = None, None  # (the branch stays ik0's: an index (base − d | base + d), which turning the basis by z shifts alike)
    return ik


def identified(ik0: CrankIK, m: dict):
    """The legs of a mechanism's values {legs 66, zero 6?, lash 6?} (host/cal/geomsolve.py, host/cal/geomstore.py ik): ik0 with the
    legs' deviations, each zero added to its leg's, wrapped for the drives' backlash when there is one (kin/lash.py LashIK). The one place
    the identified legs are built: the host's, the judge's and the identification's."""
    from .lash import LashIK

    d = np.array(m["legs"], float).reshape(ik0.n, NL)
    if m.get("zero") is not None:
        d[:, NAMES.index("z")] += np.asarray(m["zero"], float)
    ik = ik_of(ik0, d)
    return ik if m.get("lash") is None else LashIK(ik, m["lash"])


def touch(n_legs: int = 6) -> np.ndarray:
    """(legs, 66) bool: a leg's crank residual moves with that leg's own 11 entries only."""
    t = np.zeros((n_legs, n_legs * NL), bool)
    for i in range(n_legs):
        t[i, i * NL:(i + 1) * NL] = True
    return t
