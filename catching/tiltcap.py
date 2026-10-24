"""The certified tilt off the centre line (catching/tiltreach.py home.tilt), read by the planners and the tick.

`caps(poses)` is the most tilt (deg, the plate normal from vertical) the table allows at each pose's x, y, z toward
its push sector: the least of the bracketing nodes in z, azimuth and d (home.lateral's conservative interpolation,
catching/slide.py reach) and of the bracketing push sectors (the pose's own, and its neighbour when the push azimuth
is within SECTOR_TOL of the border); 0 outside the table. Never more than 8° (the table's CAP: all it proves).
`within(poses)` is steer's plan check (catching/steer.py _rates_ok), `fit(pose, base)` the tick's guard: the tilt part
(pose − base) scaled down until the pose is within the same cap (cap1: never interpolated upward; level at worst).
`cap1` is `caps` for one pose without numpy (~5 µs: the tick's).
`at_home(base)`: the one place the table does not bound the tilt, the certified home pose itself (home.balance, the
cone about Balance's pivot: what Balance's own cap is read from).
"""

from __future__ import annotations

import bisect
import math

import numpy as np

from .machine import assets
from .tiltreach import VERSION

TOL = 0.05  # deg past the cap let through: ρ·0.05° = 0.13 mm of the error ball's 1.5 (a ramp's tail on a 0 node)
SECTOR_TOL = 1.0  # deg of push azimuth: within it of a sector's border the neighbour's cap counts too (float at the border)
HOME_TOL = 1e-6  # mm: a base this close to home.pose is at it (the glide's quintic ends at home to float)
_T: list = [None, None]  # (the motion space it was read from, its arrays and lists)


class TableError(RuntimeError):
    """home.tilt is missing, of another version, or not on home.lateral's grid: run `uv run python -m catching.tiltreach`."""


def _table() -> dict:
    """home.tilt as arrays (and nested lists for cap1), re-read when catching/machine.py's assets() is."""
    ms = assets()[1]
    if _T[0] is not ms:
        t, lat = ms["home"].get("tilt"), ms["home"].get("lateral")
        if t is None or t.get("version") != VERSION:
            raise TableError(f"motion_space.json has no home.tilt version {VERSION}: run `uv run python -m "
                             f"catching.tiltreach` (npm run space's step)")
        if lat is None or any(t[k] != lat[k] for k in ("z", "az", "err")):  # (certified on that grid, at that error)
            raise TableError("motion_space.json home.tilt is not on home.lateral's grid and error (one was rebuilt "
                             "without the other): run `uv run python -m catching.tiltreach`")
        cap = np.asarray(t["cap"], float)
        _T[:] = [ms, {"z": np.asarray(t["z"], float), "az": np.asarray(t["az"], float), "d": np.asarray(t["d"], float),
                      "cap": cap, "any": cap.min(axis=3, keepdims=True), "S": int(t["sectors"]),
                      "lists": (list(t["z"]), cap.tolist()), "dl": [float(x) for x in t["d"]],
                      "home": np.asarray(ms["home"]["pose"], float)}]
    return _T[1]


def at_home(base) -> np.ndarray | bool:
    """Whether each base (a pose, or n × 6) is at the certified home pose (home.pose, x, y, z): the table bounds every
    other base, however near (home.balance certifies Balance's cone there and nowhere else)."""
    home = _table()["home"]
    base = np.asarray(base, float)
    return (np.abs(base[..., :3] - home[:3]) <= HOME_TOL).all(axis=-1)


def lean(poses: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(θ deg, φ rad) of each pose's (roll, pitch): balance/envelope.py tilt's inverse (n = (sin p, −sin r·cos p))."""
    r, p = np.radians(poses[..., 3]), np.radians(poses[..., 4])
    n0, n1 = np.sin(p), -np.sin(r) * np.cos(p)
    return np.degrees(np.arcsin(np.minimum(np.hypot(n0, n1), 1.0))), np.arctan2(n1, n0)


def sectors(phi: np.ndarray, S: int) -> tuple[np.ndarray, np.ndarray]:
    """The push sector of each azimuth φ (rad), and the neighbour it is within SECTOR_TOL of (else the same)."""
    f = phi / (2 * math.pi / S)
    s0 = np.floor(f).astype(int)
    fr, tol = f - s0, math.radians(SECTOR_TOL) / (2 * math.pi / S)
    return s0 % S, np.where(fr < tol, s0 - 1, np.where(fr > 1 - tol, s0 + 1, s0)) % S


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
    ss = sectors(phi, S) if sector is None else (np.full(len(poses), max(sector, 0)),)  # (a given one: no neighbour)
    out = np.full(len(poses), np.inf)
    for k in (k0, k1):
        for a in (i, i + 1):
            for b in (j, (j + 1) % len(azs)):
                for s in ss:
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
    i = min(max(bisect.bisect_left(zs, z) - 1, 0), len(zs) - 2)
    j = int((math.degrees(math.atan2(y, x)) % 360.0) // astep) % na
    r, p = math.radians(pose[3]), math.radians(pose[4])
    w = 2 * math.pi / S
    f = math.atan2(-math.sin(r) * math.cos(p), math.sin(p)) / w
    s0 = math.floor(f)
    fr, tol = f - s0, math.radians(SECTOR_TOL) / w
    ss = {s0 % S, (s0 - 1 if fr < tol else s0 + 1 if fr > 1 - tol else s0) % S}
    return min(cap[a][b][k][s] for a in (i, i + 1) for b in (j, (j + 1) % na) for k in (k0, k1) for s in ss)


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


def fit(pose: np.ndarray, base: np.ndarray, ceil: float = 1.0, floor: float = 0.0,
        tries: int = 4) -> tuple[np.ndarray, float, float]:
    """(pose, s, need): base + s·(pose − base). `need` is the largest share the caps allow (1: `pose` itself, within its
    cap; each try reads the cap where the last put it; 0: level, base, when none of `tries` does). The cap is the least
    of the bracketing nodes and sectors, as the plans' (no interpolation upward: between nodes the table proves no
    more), never above the table's 8°: the caller exempts the certified home pose (at_home), nothing else.
    s = need unless the caller limits the clamp's rate (a clamp that steps the tilt a degree in a tick asks the drives
    16–20 krpm): s ≤ `ceil` (the way back up) and s ≥ `floor` (the way down: s > need is a pose past its cap, for the
    ticks the caller's fall takes, counted by it)."""
    need = 1.0 if lean1(pose) <= cap1(pose) + TOL else 0.0
    if not need:
        s = 1.0
        for _ in range(tries):
            q = base + s * (pose - base)
            c, t = cap1(q), lean1(q)
            if t <= c + TOL:
                need = s
                break
            s *= 0.999 * c / t if t > 0 else 0.0
    s = max(min(need, ceil), floor)
    return (pose if s >= 1.0 else base + s * (pose - base) if s > 0 else base.copy()), s, need
