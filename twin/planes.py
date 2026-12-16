"""Plane cuts for a proxy's part (twin/proxies.py rule shape "planes"): the part is sliced at planes taken from its own faces, then
each piece is decomposed (twin/decomp.py), until every grown piece's overhang (twin/fat.py) is within the corner bound.

The planes come from the worst point: the faces nearest it, whose normals are turned toward it (the gap the convex pieces
bridge). Each cut is a boolean with a half-space (manifold3d, `_side`), so each side is a closed solid the decomposition accepts.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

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


HALF = 1e4  # mm: the side of the half-space box a cut intersects (far beyond any part)
CUT_SHIFT = 0.02  # mm: the cut plane sits this far into the gap, off the wall face it was taken from (a sub-PAD move)


def _side(m: trimesh.Trimesh, n: np.ndarray, o: np.ndarray) -> trimesh.Trimesh:
    """The part's material on the +n side of the plane (o, n), closed: trimesh's boolean on manifold3d. trimesh's
    slice_mesh_plane(cap=True) leaves the cut loops of a holed part (a through bore) open: its cap fails, so the side is not
    a solid (leg_5 clamp_a, the stamp's class: 439 boundary edges on the plane, both sides open)."""
    box = trimesh.creation.box(extents=[HALF] * 3)
    box.apply_transform(trimesh.geometry.align_vectors([0, 0, 1], n))
    box.apply_translation(o + n * HALF / 2)  # the box spans the plane to HALF along n
    return trimesh.boolean.intersection([m, box], engine="manifold")


def split(meshes: list[trimesh.Trimesh], planes) -> list[trimesh.Trimesh]:
    """Every mesh cut by every plane, both sides (each a closed solid, or empty when the plane misses the part). The sides stay
    trimesh objects between planes: a round trip through arrays re-merges the vertices and can open a closed side."""
    for o, n in planes:
        o = (
            o + CUT_SHIFT * n
        )  # off the wall face: a boolean against a half-space lying exactly on a face leaves open sides (257 cuts: 16 open at 0, 0 at 0.02 mm)
        out = []
        for m in meshes:
            if not (m.is_watertight and m.volume > 0):  # the boolean needs an outward, closed part: never guessed here
                raise ValueError(
                    f"a cut's input is not a closed outward solid (watertight {m.is_watertight}, volume {m.volume:.3f})"
                )
            for sgn in (1.0, -1.0):
                h = _side(m, sgn * n, o)
                if (
                    len(h.faces) == 0 or h.volume <= 1.0
                ):  # the plane misses the part on this side (a wall face lying in the plane
                    continue  # leaves a zero-volume sheet, not a solid)
                if not h.is_watertight:  # a failed cut is an error, never a silent drop
                    raise ValueError(
                        f"a plane cut left an open side (watertight {h.is_watertight}, volume {h.volume:.3f} mm^3)"
                    )
                out.append(h)
        meshes = out
    return meshes


MAX_PIECES_PART = 48  # the most convex pieces a part may have, cuts included (refused past it: the RL pair budget)
CUTS = 2  # one round: the two faces nearest the worst outside point (the slot's side faces); more rounds are not used


def cut_planes[K](
    parts: dict[K, tuple[np.ndarray, np.ndarray, float]],
    uncut: dict[K, list[np.ndarray]],
    pad: float,
    run: Callable[..., Iterable] = map,
) -> dict[K, list[np.ndarray]]:
    """The convex pieces of each part (name -> (V, F, tol)) after at most one round of two plane cuts from its worst outside
    point (the uncut pieces `uncut[name]` stand when no point lies past the bound, or the cuts leave no closed side). Three
    passes: the spikes and the halves' planes are found per part (`run`: map, or a process pool's ex.map: the parts are
    independent), then every half is decomposed in one call to convex_pieces_many (one pool for the class). Refused past
    MAX_PIECES_PART pieces; the overhang is reported, not gated (twin/proxies.py: a warning)."""
    keys = list(parts)
    halves = dict(zip(keys, run(_spike_halves, [(*parts[nm], uncut[nm], pad) for nm in keys]), strict=True))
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


def _spike_halves(args: tuple) -> list[tuple[np.ndarray, np.ndarray, int]]:
    """One part's halves along its worst outside point (cut_planes' pass 1; a pool worker's job: top level, picklable)."""
    V, F, tol, uncut, pad = args
    worst, spike = 0.0, None
    for p in uncut:
        over, at = overhang_point(outer(p, pad + tol, tol), V, F)
        if over > worst:
            worst, spike = over, at
    return [] if spike is None else _halves(V, F, spike)


def _halves(V: np.ndarray, F: np.ndarray, spike: np.ndarray) -> list[tuple[np.ndarray, np.ndarray, int]]:
    """The closed sides of the part cut at the spike's walls: (vertices, faces, piece cap) each, the cap sharing the budget."""
    meshes = split([trimesh.Trimesh(V, F)], pick_planes(V, F, spike, CUTS))
    cap = max(4, MAX_PIECES_PART // max(1, len(meshes)))
    return [(*_clean(m), cap) for m in meshes]


def _clean(m: trimesh.Trimesh) -> tuple[np.ndarray, np.ndarray]:
    """A cut side's vertices and faces, without the zero-area and duplicate triangles the boolean leaves on the cut's faces: CoACD
    asserts on them (the intersection header, d0 != d2) and its worker pool dies (fb5d6096). Still a closed outward solid, or an error."""
    m = trimesh.Trimesh(m.vertices, m.faces)
    m.update_faces(m.nondegenerate_faces())
    m.update_faces(m.unique_faces())
    m.fix_normals()
    if not (m.is_watertight and m.volume > 1.0):
        raise ValueError(
            f"a cut side is not a closed solid after its clean-up (watertight {m.is_watertight}, volume {m.volume:.3f})"
        )
    return np.asarray(m.vertices), np.asarray(m.faces)
