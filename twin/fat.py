"""The proxy check (twin/proxies.py): how far a grown proxy reaches past its part, and how much of the part its convex pieces hold.

The gate is the overhang: the one-sided (directed) Hausdorff distance from the grown proxy's surface to its part's surface,
the farthest a proxy surface point lies from the part. A correctly padded proxy lies PAD + TOL outside the mesh everywhere
(twin/outer.py), so it must not exceed PAD + TOL; a proxy past that reaches over the neighbours' meshes (the contact rows).
The volume ratio of the pieces over the part is kept only as a screen for the error text: it misleads on thin parts, where
padding alone pushes a correct clamp past 2x.
"""

from __future__ import annotations

import hashlib

import numpy as np
import trimesh
from scipy.spatial import ConvexHull

from .nbwind import inside
from .tessellation import CHORD

PAD = CHORD  # mm: how far the true surface may bulge past the tessellation's vertices
TOL = CHORD  # mm: how far a grown hull's few planes may overstep it (twin/outer.py)

_SOLIDS: dict[
    str, trimesh.Trimesh
] = {}  # a part's merged, consistently wound mesh, by its arrays' content (one build asks per piece)


def solid(pts: np.ndarray, faces: np.ndarray) -> trimesh.Trimesh:
    """The part's mesh merged (a tessellation repeats its vertices on every face) and wound one way (fix_normals: a tessellation's
    faces need not agree, and the winding number counts their signs), so the inside test and the distance agree with each other."""
    key = hashlib.sha256(np.ascontiguousarray(pts).tobytes() + np.ascontiguousarray(faces).tobytes()).hexdigest()
    if (mesh := _SOLIDS.get(key)) is None:
        mesh = trimesh.Trimesh(pts, faces)
        if not mesh.is_watertight:
            raise ValueError("the part's mesh is not watertight: its inside test is not defined (check the STEP)")
        mesh.fix_normals()
        _SOLIDS[key] = mesh
    return mesh


def part_volume(pts: np.ndarray, faces: np.ndarray) -> float:
    """The closed mesh's volume (mm³): its outward triangles' signed sum."""
    a, b, c = (pts[faces[:, i]] for i in range(3))
    return float(abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6)


def pieces_fatness(pieces: list[np.ndarray], pts: np.ndarray, faces: np.ndarray) -> float:
    """The pieces' convex hulls' volume over the part's (the screen)."""
    return float(sum(ConvexHull(p).volume for p in pieces) / part_volume(pts, faces))


def fatness(pts: np.ndarray, faces: np.ndarray) -> float:
    """The convex hull of the whole part's points over the part's volume, as meshed."""
    return pieces_fatness([pts], pts, faces)


def surface_points(verts: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """A surface sample: each triangle's vertices, edge midpoints and centroid."""
    tri = verts[faces]
    mids = [(tri[:, i] + tri[:, (i + 1) % 3]) / 2 for i in range(3)]
    return np.vstack([tri.reshape(-1, 3), *mids, tri.mean(axis=1)])


def overhang_point(grown: np.ndarray, pts: np.ndarray, faces: np.ndarray) -> tuple[float, np.ndarray | None]:
    """The grown proxy's overhang (mm) and the surface sample where it is: the farthest of its surface samples that lie
    OUTSIDE the part's solid, from the part's surface. Samples inside the solid count 0 (a piece's interface faces lie in it)."""
    mesh = solid(pts, faces)
    hull = ConvexHull(grown)
    samples = surface_points(grown, hull.simplices)
    outside = samples[
        ~inside(mesh.vertices, mesh.faces, samples)
    ]  # the winding number (twin/nbwind.py), not trimesh's ray test
    if len(outside) == 0:
        return 0.0, None
    _, dist, _ = trimesh.proximity.closest_point(mesh, outside)  # the exact distance to the part's surface
    k = int(np.argmax(dist))
    return float(dist[k]), outside[k]


def overhang(grown: np.ndarray, pts: np.ndarray, faces: np.ndarray) -> float:
    """The grown proxy's overhang (mm): see overhang_point."""
    return overhang_point(grown, pts, faces)[0]


def uncovered(grown: list[np.ndarray], pts: np.ndarray, faces: np.ndarray) -> float:
    """The converse of the overhang: the worst surface sample of the part (mm) outside every grown piece; <= 0 when each sample
    lies inside one. A dropped side or a hole in the cover leaves its surface uncovered: the proxy would not reach its mesh."""
    samples = surface_points(pts, faces)
    best = np.full(len(samples), np.inf)
    for g in grown:
        eq = ConvexHull(g).equations
        best = np.minimum(best, (samples @ eq[:, :3].T + eq[:, 3]).max(axis=1))
    return float(best.max())


def flag_fat(
    nm: str | None,
    rule,
    pieces: list[np.ndarray],
    grown: list[np.ndarray],
    pts: np.ndarray,
    faces: np.ndarray,
    flagged: list,
) -> None:
    """Note the proxy `nm` if a grown piece overhangs its part past PAD + TOL (unless its Rule is fat_ok: its clearance is
    measured). `pieces` are the raw convex pieces (the screen); `grown` is what the proxy is made of."""
    cover = uncovered(grown, pts, faces)  # refused, never flagged: a proxy that does not reach its own mesh is a bug
    if cover > 1e-9:
        raise ValueError(
            f"proxy {nm}: a surface sample of its part lies {cover:.3f} mm outside every grown piece (a dropped side or a hole in the cover; twin/fat.py uncovered)"
        )
    if rule.fat_ok:
        return
    over = max((overhang(g, pts, faces) for g in grown), default=0.0)
    if over > np.sqrt(3) * (PAD + rule.tol):  # a grown box's corner lies √3 (PAD + TOL) from the part's corner
        flagged.append((nm, over, pieces_fatness(pieces, pts, faces), rule))


def fat_report(flagged: list) -> str:
    """Every flagged proxy in one message: the build lists them all at once."""
    lines = [
        f"{len(flagged)} proxies overhang their part by more than PAD + TOL ({PAD + TOL:.2f} mm; split or axis, decomp, or fat_ok with the measured clearance; docs/pitfalls.md#contact-proxy):"
    ]
    lines += [
        f"  {nm}: overhang {over:.3f} mm (screen: pieces {r:.2f}x the part; shape {rule.shape}, split {rule.split}, axis {rule.axis})"
        for nm, over, r, rule in flagged
    ]
    return "\n".join(lines)
