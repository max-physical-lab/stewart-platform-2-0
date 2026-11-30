"""Home joint state of every leg: q with the plate level at home.

Home is defined by the crank at its CAD angle (A = 0, rig.home_heave), but
the bolted mounts leave every passive joint off its CAD angle (the upper
gimbal by ~45°). The MJCF bodies are laid out at home, so their frames need
this q. Mirrors the home attempt of space/platform.py (the leg solve from q = 0,
same Paden–Kahan subproblems and nearest-branch rule); tests pin the two equal.

Transforms are (R, t) with x' = R x + t, mm, home world = STEP coordinates.
"""

from __future__ import annotations

import numpy as np

CLOSE_MM = 1e-6  # mount closure, as space/ik.py's
CLOSE_RAD = 1e-5  # as space/ik.py's


def rot(w, a: float) -> np.ndarray:
    w = np.asarray(w, float)
    k = np.array([[0, -w[2], w[1]], [w[2], 0, -w[0]], [-w[1], w[0], 0]])
    return np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * k @ k


def screw(p, w, a: float) -> tuple[np.ndarray, np.ndarray]:
    """Rotation by a about the line through p along unit w."""
    r = rot(w, a)
    return r, np.asarray(p, float) - r @ p


def compose(a, b):
    return a[0] @ b[0], a[0] @ b[1] + a[1]


def inverse(a):
    return a[0].T, -a[0].T @ a[1]


def _wrap(x: float) -> float:
    return float(np.arctan2(np.sin(x), np.cos(x)))


def pk1(w, u, v) -> float:
    """Angle about unit w taking u to v (components ⟂ w)."""
    up, vp = u - (w @ u) * w, v - (w @ v) * w
    return float(np.arctan2(w @ np.cross(up, vp), up @ vp))


def pk2(w1, w2, p, q) -> list[tuple[float, float]]:
    """All (a, b) with Rot(w1,a)·Rot(w2,b)·p = q, axes through the origin."""
    c = w1 @ w2
    den = c * c - 1
    alpha = (c * (w2 @ p) - w1 @ q) / den
    beta = (c * (w1 @ q) - w2 @ p) / den
    n = np.cross(w1, w2)
    g2 = (p @ p - alpha ** 2 - beta ** 2 - 2 * alpha * beta * c) / (n @ n)
    if g2 < -1e-9:
        return []
    g = np.sqrt(max(0.0, g2))
    out = []
    for s in (g, -g):
        z = alpha * w1 + beta * w2 + s * n
        out.append((pk1(w1, z, q), pk1(w2, p, z)))
    return out


def _nearest(cands, prev):
    if not cands:
        raise ValueError("home pose: no IK branch")
    return min(cands, key=lambda c: sum(_wrap(x - y) ** 2 for x, y in zip(c, prev, strict=True)))


def forward(leg: dict, q) -> list[tuple[np.ndarray, np.ndarray]]:
    """Home-world transform of each chain body (crank … mount) at q."""
    out, t = [], (np.eye(3), np.zeros(3))
    for j, a in zip(leg["joints"], q, strict=True):
        w = np.array(j["dir"], float) / np.linalg.norm(j["dir"])
        t = compose(t, screw(np.array(j["point"], float), w, a))
        out.append(t)
    return out


def home_q(leg: dict) -> np.ndarray:
    """Joint vector putting the mount at its bolted home placement."""
    w = [np.array(j["dir"], float) / np.linalg.norm(j["dir"]) for j in leg["joints"]]
    lower, upper = np.array(leg["lower"]), np.array(leg["upper"])
    target = (np.array(leg["mount"]["R"]), np.array(leg["mount"]["t"]))
    u = target[0] @ upper + target[1]
    if abs(np.linalg.norm(u - lower) - np.linalg.norm(upper - lower)) > CLOSE_MM:
        raise ValueError("home pose: crank at its CAD angle does not reach the mount")
    d0 = (upper - lower) / np.linalg.norm(upper - lower)
    lo = _nearest(pk2(w[1], w[2], d0, (u - lower) / np.linalg.norm(u - lower)), (0, 0))
    g = (rot(w[1], lo[0]) @ rot(w[2], lo[1])).T @ target[0]
    up = _nearest(pk2(w[3], w[4], w[5], g @ w[5]), (0, 0))
    h = (rot(w[3], up[0]) @ rot(w[4], up[1])).T @ g
    ref = np.array([1.0, 0, 0]) if abs(w[5][0]) < 0.9 else np.array([0, 1.0, 0])
    q = np.array([0.0, *lo, *up, pk1(w[5], ref, h @ ref)])
    m = forward(leg, q)[5]
    pos = np.linalg.norm(m[0] @ upper + m[1] - u)
    ang = np.arccos(np.clip((np.trace(m[0].T @ target[0]) - 1) / 2, -1, 1))
    if pos > CLOSE_MM or ang > CLOSE_RAD:
        raise ValueError(f"home pose: mount closure off by {pos:.2e} mm, {ang:.2e} rad")
    return q
