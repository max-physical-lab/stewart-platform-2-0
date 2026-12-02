"""The simulated machine's joint vector, as the pages draw it: every leg
joint's angle read off the MuJoCo state, 6×6 rad [leg][A, Rc, R1, Rr, R2, R3]
(rig.json's chain). twin/mjcf.py sets each joint's `ref` to its home angle,
so qpos is the rig's q as it is (space/legkin.py Legs.forward places the bodies
from it). What the model really does shows: the loops' compliance, a fold.
"""

from __future__ import annotations

import numpy as np

DIGITS = 5  # rad, 1e-5 (1.1 µm at the 108.6 mm built crank): what a page needs, about float32's precision


def addresses(m, rig: dict) -> np.ndarray:
    """6×6 qpos addresses of the legs' joints in model m."""
    return np.array([[m.jnt_qposadr[m.joint(f"{j['name']}{g['index']}").id] for j in g["joints"]]
                     for g in rig["legs"]], int)


def rounded(q) -> list:
    """A joint vector (…×6×6 rad) for a page: DIGITS, as nested lists."""
    return np.round(np.asarray(q, float), DIGITS).tolist()
