"""What stands between an external camera and the ball: the plate and its mounts, the machine, other cameras.

Segments from the camera to the ball's center (mm), vectorised over any leading shape.

Cameras ON THE PLATE (the rim cameras; plant/cameras.py `ExtRig.mounted`) work in the plate frame (origin
at the platform center, z along its normal; the top face `plate_top()` up, from rig JSON): the occluders
are the plate disc (radius 140, 6 thick: a camera below the top face sees nothing above it), the six leg
mounts bolted to the plate (`posts()`: rig JSON plate_holes, 117.5 mm from the axis, 20 mm stand-in radius, a
33 × 35 mm footprint, from 16 mm below to 17 mm above the top face), and the other
cameras. The rods and cranks hang below the plate: a camera looking above the plate plane never meets them.

Cameras FIXED in the world: the machine (`Machine`): a vertical cylinder of radius 190 mm (legs reach 195 mm, the
mounts 176) from the table up to a plane parallel to the moving plate, `top` mm above the plate's origin along its
normal: the top face is 43 mm up and the mounts stand 17 mm above that: 60. So the plate's real pose (tilt,
heave) moves the lid, and a ball resting on or hopping over the plate (center ≥ top face + its radius, 20+ mm) is always
above it. Conservative: larger than the legs, motors and mounts it stands for. A camera below the lid sees nothing through it.

The cameras: spheres of 30 mm radius (board, lens barrel, mount) at the others' positions.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass

import numpy as np

from core.rig import rig_of

CAM_R = 30.0  # mm: another camera's body as a sphere
PLATE_T = 6.0  # mm: the disc's thickness (its radius is the rig's, plate_radius())
POST_RAD = 20.0  # mm: a leg mount's stand-in radius (its footprint is about 33 × 35 mm)
POST_BELOW, POST_ABOVE = (
    16.0,
    17.0,
)  # mm: a mount runs from this far below the top face to this far above it (plate frame)


@functools.cache
def plate_top() -> float:
    """The plate's top face above its origin, mm: the built plate's top at home (rig JSON) less the platform center."""
    rig = rig_of()
    return float(rig["camera"]["home_plate_top"]["z"] - rig["platform"]["center"][2])


@functools.cache
def posts() -> tuple[tuple[float, float], ...]:
    """The six leg mounts' axes on the plate, mm (plate frame): the centre of each mount's three bolt holes (rig JSON
    legs[i].plate_holes, the mating's own result, one per leg in leg order). Not the catalog's mount parts: those sit at
    their CAD placement, before they are bolted to the plate."""
    rig = rig_of()
    cx, cy = rig["platform"]["center"][:2]
    out = []
    for g in rig["legs"]:
        x, y = np.mean(np.asarray(g["plate_holes"], float)[:, :2], axis=0)
        out.append((float(x - cx), float(y - cy)))
    return tuple(out)


def post_z() -> tuple[float, float]:
    """The mounts' z extent in the plate frame, mm."""
    return plate_top() - POST_BELOW, plate_top() + POST_ABOVE


@dataclass(frozen=True)
class Machine:
    radius: float = 190.0  # mm
    top: float = 60.0  # mm above the plate origin, along the plate normal
    table: float = -80.0  # mm world z of the base's underside (catalog JSON frame/base_plate)
    center: tuple = (0.0, 0.0)  # mm, world xy of the axis


MACHINE = Machine()


def _linear(s0, s1):
    """The t in [0, 1] where s0 + t (s1 − s0) ≤ 0: (lo, hi); lo ≥ hi: none."""
    ds = s1 - s0
    with np.errstate(divide="ignore", invalid="ignore"):
        root = -s0 / ds
    inside = s0 <= 0
    lo = np.where(ds < 0, np.maximum(root, 0.0), np.where(inside, 0.0, 2.0))
    hi = np.where(ds > 0, np.minimum(root, 1.0), np.where(inside | (ds < 0), 1.0, -1.0))
    return lo, hi


def _within_radius(c, d, center, radius):
    """(lo, hi) of t in [0, 1] where the segment c + t d is within `radius` of the vertical axis through center."""
    o = (c - np.array([*center, 0.0]))[..., :2]
    a = (d[..., :2] ** 2).sum(-1)
    b = 2 * (o * d[..., :2]).sum(-1)
    k = (o**2).sum(-1) - radius**2
    disc = b * b - 4 * a * k
    with np.errstate(divide="ignore", invalid="ignore"):
        sq = np.sqrt(np.maximum(disc, 0.0))
        t1, t2 = (-b - sq) / (2 * a), (-b + sq) / (2 * a)
    straight = a < 1e-12  # (vertical segment: inside the radius or not for the whole of it)
    lo = np.where(straight, np.where(k <= 0, 0.0, 2.0), np.where(disc > 0, np.maximum(t1, 0.0), 2.0))
    hi = np.where(straight, np.where(k <= 0, 1.0, -1.0), np.where(disc > 0, np.minimum(t2, 1.0), -1.0))
    return lo, hi


def blocked_by_cylinder(c, P, center, radius: float, z0: float, z1: float) -> np.ndarray:
    """Does the segment c -> P (broadcast (..., 3)) cross the vertical cylinder (axis through center, z in [z0, z1])?"""
    c, P = np.broadcast_arrays(np.asarray(c, float), np.asarray(P, float))
    d = P - c
    lo, hi = _within_radius(c, d, center, radius)
    for l2, h2 in (_linear(z0 - c[..., 2], z0 - P[..., 2]), _linear(c[..., 2] - z1, P[..., 2] - z1)):
        lo, hi = np.maximum(lo, l2), np.minimum(hi, h2)
    return lo < hi - 1e-9


@functools.cache
def plate_radius() -> float:
    """The disc's radius, mm: the served rig's platform.radius (the one geometry source; read once)."""
    return float(rig_of()["platform"]["radius"])


def blocked_on_plate(c, P) -> np.ndarray:
    """Plate frame: does the segment c -> P meet the plate disc or one of the leg mounts?"""
    top = plate_top()
    out = blocked_by_cylinder(c, P, (0.0, 0.0), plate_radius(), top - PLATE_T, top)
    z0, z1 = post_z()
    for x, y in posts():
        out |= blocked_by_cylinder(c, P, (x, y), POST_RAD, z0, z1)
    return out


def blocked_by_machine(c, P, R, x, m: Machine = MACHINE) -> np.ndarray:
    """World frame: does the segment c -> P cross the machine's region? R, x: the plate's rotation and origin (mm)."""
    c, P = np.broadcast_arrays(np.asarray(c, float), np.asarray(P, float))
    d = P - c
    lo, hi = _within_radius(c, d, m.center, m.radius)
    n, q = np.asarray(R, float)[:, 2], np.asarray(x, float)
    s0, s1 = (c - q) @ n - m.top, (P - q) @ n - m.top
    for l2, h2 in (_linear(s0, s1), _linear(m.table - c[..., 2], m.table - P[..., 2])):  # under the lid, over the table
        lo, hi = np.maximum(lo, l2), np.minimum(hi, h2)
    return lo < hi - 1e-9


def blocked_by_sphere(c, P, center, r: float = CAM_R) -> np.ndarray:
    """Does the segment c -> P pass within r of `center` (and not start inside it)?"""
    c, P = np.broadcast_arrays(np.asarray(c, float), np.asarray(P, float))
    d = P - c
    L2 = (d * d).sum(-1)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.clip(((np.asarray(center, float) - c) * d).sum(-1) / L2, 0.0, 1.0)
    near = np.linalg.norm(c + t[..., None] * d - center, axis=-1)
    return (near < r) & (np.linalg.norm(c - center, axis=-1) > r)
