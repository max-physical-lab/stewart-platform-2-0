"""The certified tilt off the centre line (catching/tiltreach.py home.tilt), read by the planners and the tick.

`caps(poses)` is the most tilt (deg, the plate normal from vertical) the table allows at each pose's x, y, z toward
its push sector: the least of the bracketing nodes in z, azimuth and d (home.lateral's conservative interpolation,
catching/slide.py reach); 0 outside the table.
`within(poses)` is steer's plan check (catching/steer.py _rates_ok), `fit(pose, base)` the tick's guard: the tilt part
(pose − base) scaled down until the pose is within its cap (steer's _next, the glide's Balance; level at worst).
`cap1` is `caps` for one pose without numpy (~5 µs: the tick's).
"""

from __future__ import annotations

import bisect
import math

import numpy as np

from .machine import assets
from .tiltreach import VERSION

_T: list = [None, None]  # (the motion space it was read from, its arrays and lists)


def _table() -> dict:
    """home.tilt as arrays (and nested lists for cap1), re-read when catching/machine.py's assets() is."""
    ms = assets()[1]
    if _T[0] is not ms:
        t = ms["home"].get("tilt")
        if t is None or t.get("version") != VERSION:
            raise RuntimeError(f"motion_space.json has no home.tilt version {VERSION}: run `uv run python -m "
                               f"catching.tiltreach` (npm run space's step)")
        cap = np.asarray(t["cap"], float)
        _T[:] = [ms, {"z": np.asarray(t["z"], float), "az": np.asarray(t["az"], float), "d": np.asarray(t["d"], float),
                      "cap": cap, "S": int(t["sectors"]), "lists": (list(t["z"]), cap.tolist()), "dl": [float(x) for x in t["d"]]}]
    return _T[1]


def lean(poses: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(θ deg, φ rad) of each pose's (roll, pitch): balance/envelope.py tilt's inverse (n = (sin p, −sin r·cos p))."""
    r, p = np.radians(poses[..., 3]), np.radians(poses[..., 4])
    n0, n1 = np.sin(p), -np.sin(r) * np.cos(p)
    return np.degrees(np.arcsin(np.minimum(np.hypot(n0, n1), 1.0))), np.arctan2(n1, n0)


def caps(poses) -> np.ndarray:
    """deg: the certified tilt at each pose (n × 6, or one pose) toward its own push."""
    T = _table()
    poses = np.atleast_2d(np.asarray(poses, float))
    zs, azs, ds, cap, S = T["z"], T["az"], T["d"], T["cap"], T["S"]
    z, d = poses[:, 2], np.hypot(poses[:, 0], poses[:, 1])
    az = np.degrees(np.arctan2(poses[:, 1], poses[:, 0])) % 360.0
    _, phi = lean(poses)
    i = np.clip(np.searchsorted(zs, z) - 1, 0, len(zs) - 2)
    j = (az // (azs[1] - azs[0])).astype(int) % len(azs)
    k0 = np.clip(np.searchsorted(ds, d, side="right") - 1, 0, len(ds) - 1)
    k1 = np.minimum(k0 + (d > ds[k0]), len(ds) - 1)
    s = (np.floor(phi / (2 * math.pi / S)).astype(int)) % S
    out = np.full(len(poses), np.inf)
    for k in (k0, k1):
        for a in (i, i + 1):
            for b in (j, (j + 1) % len(azs)):
                out = np.minimum(out, cap[a, b, k, s])
    inside = (z >= zs[0]) & (z <= zs[-1]) & (d <= ds[-1])
    return np.where(inside, out, 0.0)


def cap1(pose) -> float:
    """caps for one pose, in plain Python (the tick's)."""
    T = _table()
    zs, cap = T["lists"]
    S, na, nd = T["S"], len(T["az"]), len(T["d"])
    astep, ds = float(T["az"][1] - T["az"][0]), T["dl"]
    x, y, z = float(pose[0]), float(pose[1]), float(pose[2])
    d = math.hypot(x, y)
    if not zs[0] <= z <= zs[-1] or d > ds[-1]:
        return 0.0
    k0 = bisect.bisect_right(ds, d) - 1
    k1 = min(k0 + (d > ds[k0]), nd - 1)
    i = min(max(int(np.searchsorted(T["z"], z)) - 1, 0), len(zs) - 2)
    j = int((math.degrees(math.atan2(y, x)) % 360.0) // astep) % na
    r, p = math.radians(pose[3]), math.radians(pose[4])
    s = int(math.floor(math.atan2(-math.sin(r) * math.cos(p), math.sin(p)) / (2 * math.pi / S))) % S
    return min(cap[a][b][k][s] for a in (i, i + 1) for b in (j, (j + 1) % na) for k in (k0, k1))


def lean1(pose) -> float:
    """θ deg of one pose (plain Python)."""
    r, p = math.radians(pose[3]), math.radians(pose[4])
    return math.degrees(math.asin(min(1.0, math.hypot(math.sin(p), math.sin(r) * math.cos(p)))))


def within(poses: np.ndarray) -> bool:
    """Every pose's tilt within its certified cap."""
    return bool((lean(poses)[0] <= caps(poses) + 1e-9).all())


def fit(pose: np.ndarray, base: np.ndarray, tries: int = 4) -> tuple[np.ndarray, bool]:
    """(pose, clamped): `pose` if its tilt is within its cap, else base + s·(pose − base) at the s the caps allow (each
    try reads the cap where the last put it), level (base) when none of `tries` does."""
    th = lean1(pose)
    if th <= cap1(pose) + 1e-9:
        return pose, False
    s = 1.0
    for _ in range(tries):
        q = base + s * (pose - base)
        c, t = cap1(q), lean1(q)
        if t <= c + 1e-9:
            return q, True
        s *= 0.999 * c / t if t > 0 else 0.0
    return base.copy(), True
