"""Rotations: about a unit axis (Rodrigues), from a rotation vector."""

from __future__ import annotations

import numpy as np


def rot(w, q):
    """The rotation by q (rad, any shape S) about the unit axes w (3, or S×3) -> S×3×3 (3×3 for a scalar q)."""
    w, q = np.asarray(w, float), np.asarray(q, float)
    x, y, z = np.moveaxis(np.broadcast_to(w, q.shape + (3,)), -1, 0)
    c, s = np.cos(q), np.sin(q)
    v = 1 - c
    return np.stack(
        [
            np.stack([c + x * x * v, x * y * v - z * s, x * z * v + y * s], -1),
            np.stack([y * x * v + z * s, c + y * y * v, y * z * v - x * s], -1),
            np.stack([z * x * v - y * s, z * y * v + x * s, c + z * z * v], -1),
        ],
        -2,
    )


def rotvec(v) -> np.ndarray:
    """The rotation matrix of the rotation vector v (rad): |v| about v/|v|; the identity for v = 0."""
    v = np.asarray(v, float)
    a = float(np.linalg.norm(v))
    return np.eye(3) if a < 1e-12 else rot(v / a, a)
