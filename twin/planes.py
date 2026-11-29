"""Plane cuts for a proxy's part (twin/proxies.py rule shape "planes"): the part is sliced at planes taken from its own faces, then
each piece is decomposed (twin/decomp.py), until every grown piece's overhang (twin/fat.py) is within the corner bound.

The planes come from the worst point: the faces nearest it, whose normals are turned toward it (the gap the convex pieces
bridge). Slicing is trimesh's (`slice_mesh_plane`, capped), so each side is a closed solid the decomposition accepts.
"""

from __future__ import annotations

import numpy as np
import trimesh

from .decomp import convex_pieces_many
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


def cut_planes[K](parts: dict[K, tuple[np.ndarray, np.ndarray, float]], uncut: dict[K, list[np.ndarray]],
                  pad: float) -> dict[K, list[np.ndarray]]:
    """The convex pieces of each part (name -> (V, F, tol)) after at most one round of two plane cuts from its worst outside
    point (the uncut pieces `uncut[name]` stand when no point lies past the bound, or the cuts leave no closed side). Two
    batched passes: the spikes and the halves' planes are found per part (cheap slicing), then every half is decomposed in
    one call to convex_pieces_many (one pool for the class). Refused past MAX_PIECES_PART pieces; the overhang is reported,
    not gated (twin/proxies.py: a warning)."""
    halves: dict[K, list[tuple[np.ndarray, np.ndarray, int]]] = {}
    for nm, (V, F, tol) in parts.items():
        worst, spike = 0.0, None
        for p in uncut[nm]:
            over, at = overhang_point(outer(p, pad + tol, tol), V, F)
            if over > worst:
                worst, spike = over, at
        halves[nm] = [] if spike is None else _halves(V, F, spike)
    flat = [h for hs in halves.values() for h in hs]
    done = iter(convex_pieces_many(flat))  # pass 2: every half, one batch (in order)
    out: dict[K, list[np.ndarray]] = {}
    for nm, hs in halves.items():
        cut = [p for _ in hs for p in next(done)]
        if not cut:  # no spike, or the cuts left no closed side: the uncut decomposition stands
            out[nm] = uncut[nm]
            continue
        if len(cut) > MAX_PIECES_PART:
            raise ValueError(f"{nm}: {len(cut)} convex pieces after the cuts, past the budget of {MAX_PIECES_PART}")
        out[nm] = cut
    return out


def _halves(V: np.ndarray, F: np.ndarray, spike: np.ndarray) -> list[tuple[np.ndarray, np.ndarray, int]]:
    """The closed sides of the part cut at the spike's walls: (vertices, faces, piece cap) each, the cap sharing the budget."""
    meshes = split([(V, F)], pick_planes(V, F, spike, CUTS))
    cap = max(4, MAX_PIECES_PART // max(1, len(meshes)))
    return [(v, f, cap) for v, f in meshes]
