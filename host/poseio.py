"""A pose from outside (a page's message): 6 finite numbers [x, y, z mm, roll, pitch, yaw deg]. A module of its own with numpy only: the real
machine's path imports it (host/served/realmove.py), and host/motion.py (which loads the simulator's dynamics) must not be on that path (Q10)."""

from __future__ import annotations

import numpy as np


def as_pose(x) -> np.ndarray:
    """A pose from outside (a page): 6 finite numbers [mm, deg], else ValueError."""
    p = np.asarray(x, float)
    if p.shape != (6,) or not np.isfinite(p).all():
        raise ValueError(f"pose {x!r}: want 6 finite numbers [x, y, z mm, roll, pitch, yaw deg]")
    return p
