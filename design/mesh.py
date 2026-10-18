"""Rigid transforms and three.js-identical meshes for the design variants.

A transform is (R 3×3, t 3) as numpy arrays; a rig stores its mounts as
{R: nested 3×3 lists, t}. Meshes the variants make (spacers, plate disks,
stretched parts) carry float32 vertices as three.js's Float32BufferAttribute
does, so the JS and Python variants hold the same numbers: cylinder() is
CylinderGeometry (same vertices, facets and winding), apply4() is
BufferGeometry.applyMatrix4 (double arithmetic in three.js's order, stored
float32). Rigid moves of existing parts stay exact (a scene's rest
transforms, space/collide.py).
"""

from __future__ import annotations

import numpy as np

from space.scene import Mesh

I3 = np.eye(3)
ID = (I3, np.zeros(3))


def f32(x) -> np.ndarray:
    """Rounded to float32 (a Float32BufferAttribute write), kept float64."""
    return np.asarray(x, float).astype(np.float32).astype(float)


def T(spec: dict) -> tuple:
    """A rig transform {R, t} -> (R, t)."""
    return np.array(spec["R"], float).reshape(3, 3), np.array(spec["t"], float)


def nest(G: tuple) -> dict:
    return {"R": np.asarray(G[0], float).tolist(), "t": np.asarray(G[1], float).tolist()}


def compose(A: tuple, B: tuple) -> tuple:
    return A[0] @ B[0], A[0] @ B[1] + A[1]


def inv(G: tuple) -> tuple:
    Rt = G[0].T
    return Rt, -(Rt @ G[1])


def apply(G: tuple, x) -> np.ndarray:
    return G[0] @ np.asarray(x, float) + G[1]


def rz(a: float) -> np.ndarray:
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])


def wrap(x):
    return np.arctan2(np.sin(x), np.cos(x))


def az(p) -> float:
    return float(np.arctan2(p[1], p[0]))


def verts(s, pid: str) -> np.ndarray:
    """A part's vertices in CAD coordinates (its rest move applied)."""
    V = s.meshes[pid].V
    G = (s.rest or {}).get(pid)
    return V if G is None else V @ G[0].T + G[1]


def cylinder(radius: float, height: float, segments: int) -> Mesh:
    """three.js CylinderGeometry(radius, radius, height, segments): axis y,
    centered; torso then the top and bottom caps."""
    half = height / 2
    u = np.arange(segments + 1) / segments
    theta = u * (np.pi * 2) + 0
    sin, cos = np.sin(theta), np.cos(theta)
    ring = lambda y: np.stack([radius * sin, np.full_like(sin, y), radius * cos], 1)  # noqa: E731
    torso = np.concatenate([ring(-0 * height + half), ring(-1 * height + half)])
    n = segments + 1
    x = np.arange(segments)
    a, b, c, d = x, x + n, x + n + 1, x + 1
    faces = [np.stack([np.stack([a, b, d], 1), np.stack([b, c, d], 1)], 1).reshape(-1, 3)]  # per x: abd, bcd
    V, start = [torso], 2 * n
    for sign in (1, -1):
        center = np.tile([0.0, half * sign, 0.0], (segments, 1))
        rim = ring(half * sign)
        V += [center, rim]
        cidx, iidx = start + x, start + segments + x
        faces.append(np.stack([iidx, iidx + 1, cidx], 1) if sign > 0 else np.stack([iidx + 1, iidx, cidx], 1))
        start += segments + n
    return Mesh(f32(np.concatenate(V)), np.concatenate(faces).astype(np.int64))


def apply4(mesh: Mesh, M: np.ndarray) -> Mesh:
    """BufferGeometry.applyMatrix4 with an affine M (4×4, row-major)."""
    x, y, z = mesh.V.T
    out = [((M[i, 0] * x + M[i, 1] * y) + M[i, 2] * z) + M[i, 3] for i in range(3)]
    return Mesh(f32(np.stack(out, 1)), mesh.F)


def rot_x(angle: float) -> np.ndarray:
    """Matrix4.makeRotationX."""
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[1, 0, 0, 0], [0, c, -s, 0], [0, s, c, 0], [0, 0, 0, 1.0]])


def translation(v) -> np.ndarray:
    M = np.eye(4)
    M[:3, 3] = v
    return M


def from_unit_vectors(a, b) -> np.ndarray:
    """Quaternion.setFromUnitVectors(a, b) -> (x, y, z, w)."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    r = a @ b + 1
    if r < np.finfo(float).eps:
        q = np.array([-a[1], a[0], 0, 0.0]) if abs(a[0]) > abs(a[2]) else np.array([0, -a[2], a[1], 0.0])
    else:
        q = np.array([a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0], r])
    n = np.sqrt(q @ q)
    return q * (1 / n)


def compose4(position, q) -> np.ndarray:
    """Matrix4.compose(position, quaternion, unit scale), row-major."""
    x, y, z, w = q
    x2, y2, z2 = x + x, y + y, z + z
    xx, xy, xz, yy, yz, zz = x * x2, x * y2, x * z2, y * y2, y * z2, z * z2
    wx, wy, wz = w * x2, w * y2, w * z2
    return np.array([[1 - (yy + zz), xy - wz, xz + wy, position[0]],
                     [xy + wz, 1 - (xx + zz), yz - wx, position[1]],
                     [xz - wy, yz + wx, 1 - (xx + yy), position[2]], [0, 0, 0, 1.0]])
