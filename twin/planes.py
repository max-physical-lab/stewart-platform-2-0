"""Plane cuts for a proxy's part (twin/proxies.py rule shape "planes"): the part is sliced at planes taken from its own faces, then
each piece is decomposed (twin/decomp.py), until every grown piece's overhang (twin/fat.py) is within the corner bound.

The planes come from the worst point: the faces nearest it, whose normals are turned toward it (the gap the convex pieces
bridge). Slicing is trimesh's (`slice_mesh_plane`, capped), so each side is a closed solid the decomposition accepts.
"""

from __future__ import annotations

import numpy as np
import trimesh

from .decomp import convex_pieces
from .fat import overhang_point
from .outer import outer


def pick_planes(V: np.ndarray, F: np.ndarray, spike: np.ndarray, k: int = 2) -> list[tuple[np.ndarray, np.ndarray]]:
    """(origin, normal) of the two walls of the gap at the spike: the face nearest it, and the nearest face whose normal
    opposes the first (the wall across the gap). Each normal is turned toward the spike (into the gap)."""
    mesh = trimesh.Trimesh(V, F)
    centres, normals = mesh.triangles_center, mesh.face_normals
    order = np.argsort(np.linalg.norm(centres - spike, axis=1))
    first = int(order[0])
    opposing = [int(f) for f in order if np.dot(normals[f], normals[first]) < -0.5]
    picked = [first] + opposing[: k - 1]
    planes = []
    for f in picked:
        n = normals[f]
        if np.dot(n, spike - centres[f]) < 0:
            n = -n
        planes.append((centres[f], n))
    return planes


def split(meshes: list[tuple[np.ndarray, np.ndarray]], planes) -> list[tuple[np.ndarray, np.ndarray]]:
    """Every mesh sliced by every plane, both sides, each side capped (closed)."""
    for o, n in planes:
        out = []
        for v, f in meshes:
            m = trimesh.Trimesh(v, f)
            for sgn in (1.0, -1.0):
                h = trimesh.intersections.slice_mesh_plane(m, sgn * n, o, cap=True)
                if h is None or len(h.faces) == 0:
                    continue
                h = trimesh.Trimesh(h.vertices, h.faces)  # merged
                h.update_faces(h.nondegenerate_faces())  # the caps' zero-area triangles abort CoACD's manifold check
                h.update_faces(h.unique_faces())
                h.fix_normals()
                if h.is_watertight and h.volume > 1.0:
                    out.append((np.asarray(h.vertices), np.asarray(h.faces)))
        meshes = out
    return meshes


MAX_PIECES_PART = 48  # the most convex pieces a part may have, cuts included (refused past it: the RL pair budget)
CUTS = 2  # one round: the two faces nearest the worst outside point (the slot's side faces); more rounds are not used


def cut_pieces(V: np.ndarray, F: np.ndarray, pad: float, tol: float) -> list[np.ndarray]:
    """The convex pieces of the part after at most one round of two plane cuts from its worst outside point (none if the
    uncut decomposition already has no point past the bound). Refused past MAX_PIECES_PART pieces. The overhang is reported,
    not gated (twin/proxies.py: a warning)."""
    pieces = convex_pieces(V, F)
    worst, spike = 0.0, None
    for p in pieces:
        over, at = overhang_point(outer(p, pad + tol, tol), V, F)
        if over > worst:
            worst, spike = over, at
    if spike is None:
        return pieces
    meshes = split([(V, F)], pick_planes(V, F, spike, CUTS))
    cap = max(4, MAX_PIECES_PART // max(1, len(meshes)))
    cut = [p for v, f in meshes for p in convex_pieces(v, f, cap)]
    if not cut:  # the cuts left no closed side: the uncut decomposition stands
        return pieces
    if len(cut) > MAX_PIECES_PART:
        raise ValueError(f"{len(cut)} convex pieces after the cuts, past the budget of {MAX_PIECES_PART}")
    return cut
