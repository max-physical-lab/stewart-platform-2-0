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
shield's: catching/shield*.py reads it from here.
`fit(pose, base)` is the guard: the tilt part (pose − base) scaled down until the pose is within g (level at worst).
`at_home(base)`: the one place the table does not bound the tilt, the certified home pose itself (home.balance, the
cone about Balance's pivot: what Balance's own cap is read from).
"""

from __future__ import annotations

import bisect
import math

import numpy as np

from .machine import assets
from .tiltkern import env1, envs
from .tiltreach import VERSION

TOL = 0.01  # deg past g let through (a quintic's tail between the plan's samples; ρ·0.01° = 0.03 mm of the error ball's 1.5)
SLOPE = 2.0  # deg of cap per mm the guard's cap falls away from a cell (g's Lipschitz constant: a slide of 500 mm/s moves it 1000°/s). The plans read g too, so
# it is also how much of a cell a plan may use: 1.0 cost vh 500 ψ 90 −9 / −12 pts of catches, 4.0 gave the guard's steps back to the drives (golf limit:speed 1 → 7 at ψ 180); 2.0 between (docs/catching-frontier.md §4)
SLOPE_PHI = 0.4  # deg of cap per deg of push azimuth off a sector (only the sector and its two neighbours count: 0.4 · 45° > 8°)
REACH = 8.0  # deg: the table's CAP, past which no cell binds
NEED = 8.0  # deg: the most tilt the aim law, the pull-in and the heave depth plan for (catching/coslide.py aim_deg, catching/coheave.py): the table's CAP, but a name of its own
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
                      "home": np.asarray(ms["home"]["pose"], float), "M": (M := _cells(cap)), "Many": M.min(axis=3, keepdims=True),
                      "step": float(t["az"][1] - t["az"][0]), "hz": float(np.diff(t["z"]).min()), "hd": float(np.diff(t["d"]).min())}]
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


def envelope(poses, slope: float = SLOPE, slope_phi: float = SLOPE_PHI, many: bool = False,
             reach: np.ndarray | float | None = None) -> np.ndarray:
    """deg: g at each pose (module doc; catching/tiltkern.py), toward `many`: any push (the cells' least sector), no more
    than `reach` (per pose or all: a caller who asks only whether g ≥ a level makes the lookup cheaper)."""
    T = _table()
    P = np.atleast_2d(np.asarray(poses, float))
    az = np.degrees(np.arctan2(P[:, 1], P[:, 0])) % 360.0
    return envs(P[:, 2], np.hypot(P[:, 0], P[:, 1]), az, lean(P)[1], T["z"], T["d"], T["Many"] if many else T["M"], T["S"],
                T["step"], T["hz"], T["hd"], slope, slope_phi, np.ascontiguousarray(np.broadcast_to(REACH if reach is None else np.minimum(reach, REACH), (len(P),))), many)


def cap_any(poses) -> np.ndarray:
    """deg: the certified tilt at each pose toward any push (the least sector: the glide's Balance tilts any way)."""
    return caps(poses, -1)


def lean1(pose) -> float:
    """θ deg of one pose (plain Python)."""
    r, p = math.radians(pose[3]), math.radians(pose[4])
    return math.degrees(math.asin(min(1.0, math.hypot(math.sin(p), math.sin(r) * math.cos(p)))))


def within(poses: np.ndarray) -> bool:
    """Every pose's tilt within the guard's cap g (the plans never ask more than the guard lets through)."""
    return bool((lean(poses)[0] <= envelope(poses) + TOL).all())


def smooth1(pose, many: bool = False) -> float:
    """envelope for one pose, in plain Python up to the kernel (the tick's)."""
    T = _table()
    x, y = float(pose[0]), float(pose[1])
    r, p = math.radians(pose[3]), math.radians(pose[4])
    return env1(float(pose[2]), math.hypot(x, y), math.degrees(math.atan2(y, x)) % 360.0,
                math.atan2(-math.sin(r) * math.cos(p), math.sin(p)), T["z"], T["d"], T["Many"] if many else T["M"], T["S"],
                T["step"], T["hz"], T["hd"], SLOPE, SLOPE_PHI, REACH, many)


def fit(pose: np.ndarray, base: np.ndarray, ceil: float = 1.0, floor: float = 0.0,
        tries: int = 4) -> tuple[np.ndarray, float, float]:
    """(pose, s, need): base + s·(pose − base). `need` is the largest share g allows (1: `pose` itself, within g; each
    try reads g where the last put it; 0: level, base, when none of `tries` does). The plans keep to g (`within`), so
    this is the backstop: s = need, strictly downward, unless the caller limits the way back up (a clamp that lets go
    in a tick steps the tilt twice): s ≤ `ceil`. `floor` > 0 (a caller's slew of the way down) leaves a pose past g for
    the ticks it takes; the guard does not use it. The caller exempts the certified home pose (at_home), nothing else."""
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
