"""Bolted joints: where each leg's top mount really sits on the moving plate.

The CAD leaves the six mounts wherever the legs happened to point; the
physical constraint is the bolt pattern. Each mount has three M3 holes
(r=1.6) parallel to its bearing axis R3 and a flat bolt face (normal +R3,
toward the plate); the plate has six matching hole triplets (r=1.8) through
its underside. Bolting = bolt face on the underside, holes coaxial.

For each mount this solves the rigid transform A (CAD pose -> bolted pose
on the plate at its CAD position) and reports the hole-fit residual.
"""

from __future__ import annotations

from itertools import combinations, permutations

import numpy as np
from build123d import GeomType

from .features import cylinder_axes
from .step_parts import Part

BOLT_HOLE_MAX_R = 2.0  # mm; larger coaxial bores are bearings/pockets
HOLE_FIT_MM = 0.05  # max hole misalignment after fitting


def _center(p: Part) -> np.ndarray:
    c = p.solid.center()
    return np.array([c.X, c.Y, c.Z])


def _plane_hits(holes, p0, n) -> np.ndarray:
    """Intersections of hole axes with the plane (p0, n)."""
    return np.array([f + ((p0 - f) @ n) / (d @ n) * d for f, d in holes])


def _holes(parts: list[Part], normal: np.ndarray, radii: list | None = None) -> list:
    """Unique small through-holes parallel to `normal` over several parts; each
    one's radii (mm, features.cylinder_axes's) appended to `radii` if given."""
    out = []
    for p in parts:
        for g in cylinder_axes(p.solid):
            if max(g["radii"]) <= BOLT_HOLE_MAX_R and abs(g["dir"] @ normal) > 0.9999:
                if all(np.linalg.norm(np.cross(g["foot"] - f, normal)) > 0.05 for f, _ in out):
                    out.append((g["foot"], g["dir"]))
                    if radii is not None:
                        radii.append(g["radii"])
    return out


def _face(p: Part, normal: np.ndarray, outermost: bool) -> np.ndarray:
    """Center of the planar face with the given outward normal that lies
    furthest along it (outermost) — the bolt face."""
    best = None
    for f in p.solid.faces():
        if f.geom_type != GeomType.PLANE:
            continue
        c = f.center()
        nn = f.normal_at(c)
        if np.array([nn.X, nn.Y, nn.Z]) @ normal > 0.9999:
            x = np.array([c.X, c.Y, c.Z])
            if best is None or (x @ normal > best @ normal) == outermost:
                best = x
    if best is None:
        raise ValueError(f"no face with normal {normal} on {p.id}")
    return best


def _rot_to(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Smallest rotation taking unit a onto unit b."""
    v, c = np.cross(a, b), a @ b
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + k + k @ k / (1 + c)


def _kabsch(src: np.ndarray, dst: np.ndarray):
    cs, cd = src.mean(0), dst.mean(0)
    u, _, vt = np.linalg.svd((src - cs).T @ (dst - cd))
    d = np.sign(np.linalg.det(vt.T @ u.T))
    r = vt.T @ np.diag([1, 1, d]) @ u.T
    return r, cd - r @ cs


def plate_holes(plate: Part) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Plate bolt holes (points on the underside), underside point, up normal."""
    up = np.array([0.0, 0.0, 1.0])
    under = _face(plate, -up, outermost=True)
    return _plane_hits(_holes([plate], up), under, up), under, up


def hole_radius(plate: Part) -> float:
    """The plate's bolt-hole radius (mm, as the CAD has it): refused unless
    every hole is one plain bore of the same radius."""
    radii: list = []
    _holes([plate], np.array([0.0, 0.0, 1.0]), radii)
    if not radii or any(r != radii[0] or len(r) != 1 for r in radii):
        raise ValueError(f"plate bolt holes: one radius for all wanted, the CAD has {sorted(map(tuple, radii))}")
    return radii[0][0]


def _sides(t: np.ndarray) -> np.ndarray:
    return np.array([np.linalg.norm(t[i] - t[(i + 1) % 3]) for i in range(3)])


def bolt_mount(mount: list[Part], holes: np.ndarray, plate_face: np.ndarray,
               up: np.ndarray, r3_dir: np.ndarray) -> dict:
    """Rigid transform bolting one mount (its parts) to the plate: the hole
    triangle congruent to the mount's, nearest in azimuth."""
    n = r3_dir if r3_dir @ up > 0 else -r3_dir  # bolt face faces the plate
    top = max(mount, key=lambda p: float(_center(p) @ n))
    face = _face(top, n, outermost=True)
    src = _plane_hits(_holes(mount, n), face, n)
    if len(src) != 3:
        raise ValueError(f"mount {top.id}: expected 3 bolt holes, found {len(src)}")
    sides = np.sort(_sides(src))
    triplets = [holes[list(c)] for c in combinations(range(len(holes)), 3)
                if np.allclose(np.sort(_sides(holes[list(c)])), sides, atol=HOLE_FIT_MM)]
    if not triplets:
        raise ValueError(f"mount {top.id}: no plate hole triangle matches {sides}")
    r0 = _rot_to(n, up)  # CAD orientation with the face merely tilted level
    az = np.arctan2(src.mean(0)[1], src.mean(0)[0])
    tri = min(triplets, key=lambda t: abs(np.angle(np.exp(1j * (np.arctan2(*t.mean(0)[1::-1]) - az)))))
    best = None
    for perm in permutations(range(3)):  # hole order is arbitrary: try each pairing
        dst = tri[list(perm)]
        # anchor the normal too: coplanar points alone leave a mirror ambiguity
        r, t = _kabsch(np.vstack([src, src.mean(0) + 10 * n]),
                       np.vstack([dst, dst.mean(0) + 10 * up]))
        res = np.max(np.linalg.norm((src @ r.T + t) - dst, axis=1))
        ang = np.arccos(np.clip((np.trace(r @ r0.T) - 1) / 2, -1, 1))
        if res < HOLE_FIT_MM and (best is None or ang < best[2]):
            best = (r, t, ang, res)
    if best is None:
        raise ValueError(f"mount {top.id}: hole pattern does not fit any plate triplet")
    r, t, _, res = best
    gap = (face @ r.T + t - plate_face) @ up
    if abs(gap) > HOLE_FIT_MM:
        raise ValueError(f"mount {top.id}: bolt face {gap:.3f} mm off the plate underside")
    return {"R": r, "t": t, "hole_fit_mm": float(res), "triplet": tri.mean(0), "holes": tri}
