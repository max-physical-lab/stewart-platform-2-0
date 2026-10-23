"""The region's shape (rl/region.py re-exports it): a box (space/boxrun.py: each axis on its own) or a disk
(space/disk.py: the tilt pair (roll, pitch) bounded together, the other axes each on its own).

The disk certifies the plate normal's lean acos(cos roll·cos pitch) ≤ Θ (balance/envelope.py lean); the shield holds
hypot(roll, pitch) ≤ its radius (deg), inside it: the lean ≤ hypot(roll, pitch) (tests/test_rl_shape.py). A disk's
roll and pitch half-widths are one radius (the shield's: cert × SHRINK, one factor for both), so in boxes the tilt pair
is the unit disk, and a setpoint past it is scaled back radially (the Balancer's tilt cap is on the lean: the two
differ by < 0.3 % at 10°)."""

from __future__ import annotations

import functools
import json
from pathlib import Path

import numpy as np

SHAPES = ("box", "disk")


def shape() -> str:
    """The region's shape: "box" (the interim box, space/boxrun.py's) or "disk" (space/disk.py's: "kind": "disk")."""
    from .region import certified_path, kind  # rl/region.py re-exports this module: no cycle at import

    return shape_of(kind(), str(certified_path()))


@functools.cache
def shape_of(k: str, path: str) -> str:
    if k != "certified":
        return "box"
    s = json.loads(Path(path).read_text()).get("kind", "box")
    if s not in SHAPES:
        raise RuntimeError(f"{Path(path).name}: kind {s!r} ({' | '.join(SHAPES)})")
    return s


def disk_in(a: np.ndarray) -> np.ndarray:
    """(..., 6) setpoints in boxes, a disk's tilt pair scaled into the unit disk (rl/residual.py res_ticks the same, per
    tick); a box's as they are."""
    a = np.asarray(a, float)
    if shape() != "disk":
        return a
    n = np.hypot(a[..., 3], a[..., 4])
    f = np.where(n > 1.0, 1.0 / np.where(n > 0, n, 1.0), 1.0)
    out = a.copy()
    out[..., 3] *= f
    out[..., 4] *= f
    return out


def extent(u: np.ndarray) -> np.ndarray:
    """(..., 6) how far u (the region's coordinates) is off home per axis, |u|; a disk's tilt pair hypot(roll, pitch)
    on both (its one bound)."""
    e = np.abs(np.asarray(u, float))
    if shape() == "disk":
        e = e.copy()
        e[..., 3] = e[..., 4] = np.hypot(e[..., 3], e[..., 4])
    return e
