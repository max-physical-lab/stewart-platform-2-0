"""The certified tilt off the centre line (catching/tiltreach.py home.tilt), read by the planners and the tick.

`caps(poses)` is the most tilt (deg, the plate normal from vertical) the table allows at each pose's x, y, z toward
its push sector: the least of the bracketing nodes in z, azimuth and d (home.lateral's conservative interpolation,
catching/slide.py reach); 0 outside the table.
`within(poses)` is steer's plan check (catching/steer.py _rates_ok), `fit(pose, base)` the tick's guard: the tilt part
(pose − base) scaled down until the pose is within its cap, read trilinear (cap1_smooth: continuous; steer's _next,
the glide's Balance; level at worst).
`cap1` is `caps` for one pose without numpy (~5 µs: the tick's).
"""

from __future__ import annotations

import bisect
import math

import numpy as np

from .machine import assets
from .tiltreach import VERSION

TOL = 0.05  # deg past the cap let through: ρ·0.05° = 0.13 mm of the error ball's 1.5 (a ramp's tail on a 0 node)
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
                      "cap": cap, "any": cap.min(axis=3, keepdims=True), "S": int(t["sectors"]), "lists": (list(t["z"]), cap.tolist()), "dl": [float(x) for x in t["d"]], "top": float(t["cap_max"]) - 1e-9}]
    return _T[1]


def lean(poses: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(θ deg, φ rad) of each pose's (roll, pitch): balance/envelope.py tilt's inverse (n = (sin p, −sin r·cos p))."""
    r, p = np.radians(poses[..., 3]), np.radians(poses[..., 4])
    n0, n1 = np.sin(p), -np.sin(r) * np.cos(p)
    return np.degrees(np.arcsin(np.minimum(np.hypot(n0, n1), 1.0))), np.arctan2(n1, n0)


def caps(poses, sector: int | None = None) -> np.ndarray:
    """deg: the certified tilt at each pose (n × 6, or one pose) toward its own push (or toward push sector `sector`;
    −1: toward any, the least sector)."""
    T = _table()
    poses = np.atleast_2d(np.asarray(poses, float))
    zs, azs, ds, S = T["z"], T["az"], T["d"], T["S"]
    cap = T["any"] if sector == -1 else T["cap"]
    z, d = poses[:, 2], np.hypot(poses[:, 0], poses[:, 1])
    az = np.degrees(np.arctan2(poses[:, 1], poses[:, 0])) % 360.0
    _, phi = lean(poses)
    i = np.clip(np.searchsorted(zs, z) - 1, 0, len(zs) - 2)
    j = (az // (azs[1] - azs[0])).astype(int) % len(azs)
    k0 = np.clip(np.searchsorted(ds, d, side="right") - 1, 0, len(ds) - 1)
    k1 = np.minimum(k0 + (d > ds[k0]), len(ds) - 1)
    s = (np.floor(phi / (2 * math.pi / S)).astype(int)) % S if sector is None else np.full(len(poses), max(sector, 0))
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


def cap1_smooth(pose) -> float:
    """The tick guard's cap (fit): the nodes trilinear in z, azimuth and d toward the pose's own sector, not their
    least: continuous, so a guard that fires moves the tilt smoothly (the least of the corners steps between cells:
    clamped to it, the tilt stepped, 16–20 krpm asked, docs/catching-frontier.md §2). The plans keep to the least
    (within), at every host tick, so the guard is the backstop between them."""
    T = _table()
    zs, cap = T["lists"]
    S, na, nd = T["S"], len(T["az"]), len(T["d"])
    astep, ds = float(T["az"][1] - T["az"][0]), T["dl"]
    x, y, z = float(pose[0]), float(pose[1]), float(pose[2])
    d = math.hypot(x, y)
    if not zs[0] <= z <= zs[-1] or d > ds[-1]:
        return 0.0
    k0 = min(bisect.bisect_right(ds, d) - 1, nd - 2)
    i = min(max(int(np.searchsorted(T["z"], z)) - 1, 0), len(zs) - 2)
    az = math.degrees(math.atan2(y, x)) % 360.0
    j = int(az // astep) % na
    wz, wa = (z - zs[i]) / (zs[i + 1] - zs[i]), (az - j * astep) / astep
    wd = min(max((d - ds[k0]) / (ds[k0 + 1] - ds[k0]), 0.0), 1.0)
    r, p = math.radians(pose[3]), math.radians(pose[4])
    s = int(math.floor(math.atan2(-math.sin(r) * math.cos(p), math.sin(p)) / (2 * math.pi / S))) % S
    out = 0.0
    for a, fa in ((i, 1 - wz), (i + 1, wz)):
        for b, fb in ((j, 1 - wa), ((j + 1) % na, wa)):
            for k, fk in ((k0, 1 - wd), (k0 + 1, wd)):
                out += fa * fb * fk * cap[a][b][k][s]
    return out


def top() -> float:
    """deg: the table's ceiling (cap_max, less a hair): a cap there is "at least", not a bound."""
    return float(_table()["top"])


def cap_any(poses) -> np.ndarray:
    """deg: the certified tilt at each pose toward any push (the least sector: the glide's Balance tilts any way)."""
    return caps(poses, -1)


def lean1(pose) -> float:
    """θ deg of one pose (plain Python)."""
    r, p = math.radians(pose[3]), math.radians(pose[4])
    return math.degrees(math.asin(min(1.0, math.hypot(math.sin(p), math.sin(r) * math.cos(p)))))


def within(poses: np.ndarray) -> bool:
    """Every pose's tilt within its certified cap."""
    return bool((lean(poses)[0] <= caps(poses) + TOL).all())


def fit(pose: np.ndarray, base: np.ndarray, tries: int = 4) -> tuple[np.ndarray, bool]:
    """(pose, clamped): `pose` if its tilt is within its cap, else base + s·(pose − base) at the s the caps allow (each
    try reads the cap where the last put it), level (base) when none of `tries` does. A cap at the table's ceiling
    (cap_max, 8°) is not a bound: the table did not look past it (the glide's Balance near home tilts to ~9–12° on its
    own ramp, host/catch.py _glide_cap, as before)."""
    th, top = lean1(pose), float(_table()["top"])
    c0 = cap1_smooth(pose)
    if th <= c0 + TOL or c0 >= top:
        return pose, False
    s = 1.0
    for _ in range(tries):
        q = base + s * (pose - base)
        c, t = cap1_smooth(q), lean1(q)
        if t <= c + TOL:
            return q, True
        s *= 0.999 * c / t if t > 0 else 0.0
    return base.copy(), True
