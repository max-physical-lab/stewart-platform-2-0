"""What stands between an external camera and the ball: the machine's envelope and the other cameras.

Segments from the camera to the ball's center (mm, world), vectorised over any leading shape.

The machine (`Machine`): a vertical cylinder of radius `radius` (rig.json frame legs reach 195 mm, the
mounts 176 mm: 190 here) from the table up to a plane parallel to the moving plate, `top` mm above the plate's
origin along its normal. The plate's top face is 43 mm above its origin and the mounts at its rim stand 17 mm
above that (catalog.json): 60 mm. So the plate's real pose (tilt, heave) moves the lid, and a ball resting on
or hopping over the plate (center ≥ top face + its radius, 20+ mm) is always above the lid: never inside it.
Conservative where it matters: the region is larger than the legs, motors and mounts it stands for; the plate
disc (radius 140) is inside it. A camera below the lid sees nothing through the machine.

The cameras (`CAM_R`): spheres of 30 mm radius (board, lens barrel, mount) at the others' positions.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

CAM_R = 30.0  # mm: another camera's body as a sphere


@dataclass(frozen=True)
class Machine:
    radius: float = 190.0  # mm
    top: float = 60.0  # mm above the plate origin, along the plate normal
    table: float = -80.0  # mm world z of the base's underside (catalog.json frame/base_plate)
    center: tuple = (0.0, 0.0)  # mm, world xy of the axis


def _linear(s0, s1):
    """The t in [0, 1] where s0 + t (s1 − s0) ≤ 0: (lo, hi); lo ≥ hi: none."""
    ds = s1 - s0
    with np.errstate(divide="ignore", invalid="ignore"):
        root = -s0 / ds
    inside = s0 <= 0
    lo = np.where(ds < 0, np.maximum(root, 0.0), np.where(inside, 0.0, 2.0))
    hi = np.where(ds > 0, np.minimum(root, 1.0), np.where(inside | (ds < 0), 1.0, -1.0))
    return lo, hi


MACHINE = Machine()


def blocked_by_machine(c, P, R, x, m: Machine = MACHINE) -> np.ndarray:
    """Does the segment c -> P (broadcast (..., 3)) cross the machine's region? R, x: the plate's rotation and origin (mm)."""
    c, P = np.broadcast_arrays(np.asarray(c, float), np.asarray(P, float))
    d = P - c
    o = (c - np.array([*m.center, 0.0]))[..., :2]
    a = (d[..., :2] ** 2).sum(-1)
    b = 2 * (o * d[..., :2]).sum(-1)
    k = (o ** 2).sum(-1) - m.radius ** 2
    disc = b * b - 4 * a * k
    with np.errstate(divide="ignore", invalid="ignore"):
        sq = np.sqrt(np.maximum(disc, 0.0))
        t1, t2 = (-b - sq) / (2 * a), (-b + sq) / (2 * a)
    straight = a < 1e-12  # (vertical segment: inside the radius or not for the whole of it)
    lo = np.where(straight, np.where(k <= 0, 0.0, 2.0), np.where(disc > 0, np.maximum(t1, 0.0), 2.0))
    hi = np.where(straight, np.where(k <= 0, 1.0, -1.0), np.where(disc > 0, np.minimum(t2, 1.0), -1.0))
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
