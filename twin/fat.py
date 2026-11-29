"""The fat-proxy check (twin/proxies.py FAT): how much of its part a proxy's convex pieces hold, over the part's own volume.

Every proxy is checked: a whole hull, a cut (split, steps, slab) and decomposed pieces alike. A proxy past FAT overlaps the
neighbours' meshes where the part is concave (the pitfall "contact proxy"); the build collects every such proxy and raises once,
naming each, so one build lists them all.
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import ConvexHull


def part_volume(pts: np.ndarray, faces: np.ndarray) -> float:
    """The closed mesh's volume (mm³): its outward triangles' signed sum."""
    a, b, c = (pts[faces[:, i]] for i in range(3))
    return float(abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6)


def pieces_fatness(pieces: list[np.ndarray], pts: np.ndarray, faces: np.ndarray) -> float:
    """The pieces' convex hulls' volume over the part's."""
    return float(sum(ConvexHull(p).volume for p in pieces) / part_volume(pts, faces))


def fatness(pts: np.ndarray, faces: np.ndarray) -> float:
    """The convex hull of the whole part's points over the part's volume, as meshed."""
    return pieces_fatness([pts], pts, faces)


def flag_fat(nm: str | None, rule, pieces: list[np.ndarray], pts: np.ndarray, faces: np.ndarray, flagged: list) -> None:
    """Note the proxy `nm` if its pieces hold more than FAT times its part (unless its Rule is fat_ok: its clearance measured)."""
    from .proxies import FAT  # noqa: PLC0415  (twin/proxies.py imports this module)

    if not rule.fat_ok and (r := pieces_fatness(pieces, pts, faces)) > FAT:
        flagged.append((nm, r, rule))


def fat_report(flagged: list) -> str:
    """Every flagged proxy in one message: the build lists them all at once."""
    from .proxies import FAT  # noqa: PLC0415

    lines = [f"{len(flagged)} proxies hold more than {FAT:g}x their part (split or axis, decomp, or fat_ok with the "
             "measured clearance; docs/pitfalls.md#contact-proxy):"]
    lines += [f"  {nm}: {r:.2f}x (shape {rule.shape}, split {rule.split}, axis {rule.axis})" for nm, r, rule in flagged]
    return "\n".join(lines)
