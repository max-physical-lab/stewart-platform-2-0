"""The certified tilt off the centre line (catching/tiltreach.py home.tilt), read by the planners and the tick.

`caps(poses)` is the most tilt (deg, the plate normal from vertical) the table allows at each pose's x, y, z toward
its push sector: the least of the bracketing nodes in z, azimuth and d (home.lateral's conservative interpolation,
catching/slide.py reach); 0 outside the table. Never more than 8° (the table's CAP: all it proves).
`within(poses)` is steer's plan check (catching/steer.py _rates_ok); `cap1` is `caps` for one pose without numpy.
`envelope(poses)` is the tick guard's cap: g(x, φ) = min over cells c and push sectors s of
(m_cs + SLOPE·dist(x, c) + SLOPE_PHI·dist(φ, s)), m_cs the cell's least-of-brackets cap toward s, dist the mm to the cell
(0 inside) and the degrees of push azimuth to the sector, the table's edge a cell of cap 0. g ≤ caps everywhere (a pose
in a cell has that cell's term at 0 distance) and g is SLOPE-Lipschitz in x, SLOPE_PHI in φ: continuous where the least
of the brackets steps (a cliff, a sector border), so a guard that fires moves the tilt by ≤ SLOPE·|Δx| a tick, not by
the step (0.0006° of input moved a clamp 2° → 0°, ~1600°/s asked of the drives). The same construction as the RL
shield's: rl/shield*.py reads it from here.
`fit(pose, base)` is the guard: the tilt part (pose − base) scaled down until the pose is within g (level at worst).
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
SLOPE = 1.0  # deg of cap per mm the guard's cap falls away from a cell (g's Lipschitz constant: a slide of 500 mm/s moves it 500°/s)
SLOPE_PHI = 0.4  # deg of cap per deg of push azimuth off a sector (only the sector and its two neighbours count: 0.4 · 45° > 8°)
REACH = 8.0  # deg: the table's CAP, past which no cell binds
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
                      "home": np.asarray(ms["home"]["pose"], float), "M": _cells(cap)}]
    return _T[1]


def _cells(cap: np.ndarray) -> np.ndarray:
    """m_cs: the least of each cell's eight corners per push sector (z × az × d cells; az wraps)."""
    nz, _, nd, _ = cap.shape
    return np.min([np.roll(cap, -b, axis=1)[a:nz - 1 + a, :, k:nd - 1 + k] for a in (0, 1) for b in (0, 1) for k in (0, 1)], axis=0)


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
    s0 = np.floor(phi / (2 * math.pi / S)).astype(int) % S if sector is None else np.full(len(poses), max(sector, 0))
    out = np.full(len(poses), np.inf)
    for k in (k0, k1):
        for a in (i, i + 1):
            for b in (j, (j + 1) % len(azs)):
                out = np.minimum(out, cap[a, b, k, s0])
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
    s = int(math.floor(math.atan2(-math.sin(r) * math.cos(p), math.sin(p)) / (2 * math.pi / S))) % S
    return min(cap[a][b][k][s] for a in (i, i + 1) for b in (j, (j + 1) % na) for k in (k0, k1))


def _gap(x: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    return np.maximum(np.maximum(lo - x, x - hi), 0.0)


def envelope(poses, slope: float = SLOPE, slope_phi: float = SLOPE_PHI) -> np.ndarray:
    """deg: g at each pose (module doc), over the cells within REACH/slope of it (the rest cannot bind)."""
    T = _table()
    P = np.atleast_2d(np.asarray(poses, float))
    zs, ds, M, S = T["z"], T["d"], T["M"], T["S"]
    nz, na, nd = len(zs), len(T["az"]), len(ds)
    step = float(T["az"][1] - T["az"][0])
    z, d = P[:, 2], np.hypot(P[:, 0], P[:, 1])
    az = np.degrees(np.arctan2(P[:, 1], P[:, 0])) % 360.0
    th, phi = lean(P)
    reach = REACH / slope
    nzw, ndw = math.ceil(reach / float(np.diff(zs).min())) + 1, math.ceil(reach / float(np.diff(ds).min())) + 1
    nw = na // 2 if d.min() < reach else max(1, math.ceil(math.degrees(math.asin(min(1.0, reach / d.min()))) / step))
    nw = min(nw, na // 2)
    iz = np.clip(np.searchsorted(zs, z) - 1, 0, nz - 2)[:, None] + np.arange(-nzw, nzw + 1)  # (N, Z) cells
    kd = np.clip(np.searchsorted(ds, d, side="right") - 1, 0, nd - 2)[:, None] + np.arange(-ndw, ndw + 1)
    jw = (np.floor(az / step).astype(int)[:, None] + np.arange(-nw, nw + 1)) % na
    ok_z, ok_k = (iz >= 0) & (iz <= nz - 2), (kd >= 0) & (kd <= nd - 2)
    iz, kd = np.clip(iz, 0, nz - 2), np.clip(kd, 0, nd - 2)
    gz = _gap(z[:, None], zs[iz], zs[iz + 1])  # (N, Z)
    gd = _gap(d[:, None], ds[kd], ds[kd + 1])  # (N, K)
    off = (az[:, None] - jw * step) % 360.0  # the cone [a_j, a_j + step]: 0 inside, else the nearer border
    delta = np.where(off <= step, 0.0, np.minimum(off - step, 360.0 - off))
    gaz = np.where(delta < 90.0, d[:, None] * np.sin(np.radians(delta)), d[:, None])  # (N, W): mm to the cone
    dist = np.hypot(gz[:, :, None, None], np.maximum(gd[:, None, None, :], gaz[:, None, :, None]))  # (N, Z, W, K)
    w = 2 * math.pi / S
    s0 = np.floor(phi / w).astype(int)
    ss = (s0[:, None] + np.arange(-1, 2)) % S  # (N, 3) the sector and its neighbours
    off_s = np.degrees(phi[:, None] - (s0[:, None] + np.arange(-1, 2)) * w)  # deg from each sector's start
    dphi = np.where((off_s >= 0) & (off_s <= np.degrees(w)), 0.0, np.minimum(np.abs(off_s), np.abs(off_s - np.degrees(w))))
    m = M[iz[:, :, None, None, None], jw[:, None, :, None, None], kd[:, None, None, :, None], ss[:, None, None, None, :]]
    valid = ok_z[:, :, None, None, None] & ok_k[:, None, None, :, None]
    g = np.where(valid, m + slope * dist[..., None] + slope_phi * dphi[:, None, None, None, :], np.inf)
    out = np.minimum(g.reshape(len(P), -1).min(axis=1), REACH)
    edge = np.minimum(np.minimum(z - zs[0], zs[-1] - z), ds[-1] - d)  # the table's edge: a cell of cap 0 beyond it
    return np.where(edge > 0, np.minimum(out, slope * edge), 0.0)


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


def smooth1(pose) -> float:
    """envelope for one pose."""
    return float(envelope(pose)[0])


def fit(pose: np.ndarray, base: np.ndarray, ceil: float = 1.0, floor: float = 0.0,
        tries: int = 4) -> tuple[np.ndarray, float, float]:
    """(pose, s, need): base + s·(pose − base). `need` is the largest share the caps allow (1: `pose` itself, within its
    cap; each try reads the cap where the last put it; 0: level, base, when none of `tries` does). The cap is the least
    of the bracketing nodes and sectors, as the plans' (no interpolation upward: between nodes the table proves no
    more), never above the table's 8°: the caller exempts the certified home pose (at_home), nothing else.
    s = need unless the caller limits the clamp's rate (a clamp that steps the tilt a degree in a tick asks the drives
    16–20 krpm): s ≤ `ceil` (the way back up) and s ≥ `floor` (the way down: s > need is a pose past its cap, for the
    ticks the caller's fall takes, counted by it)."""
    need = 1.0 if lean1(pose) <= smooth1(pose) + TOL else 0.0
    if not need:
        s = 1.0
        for _ in range(tries):
            q = base + s * (pose - base)
            c, t = smooth1(q), lean1(q)
            if t <= c + TOL:
                need = s
                break
            s *= 0.999 * c / t if t > 0 else 0.0
    s = max(min(need, ceil), floor)
    return (pose if s >= 1.0 else base + s * (pose - base) if s > 0 else base.copy()), s, need
