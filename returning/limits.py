"""The machine's strike limits, as tables the planner checks in batches (mm, deg, s; pose terms).

- `Sheets`: motion_space.json home.strike (returning/sheet.py): per azimuth φ the certified θ_max and
  the s interval of every θ line; `inside(φ, θ, s)` (arrays) the region the planner keeps to (the
  nearer-bounded of φ's two grid azimuths, the narrower of θ's two lines, less TRACK_MM and TRACK_DEG).
- Tilt components (a, b) = θ·(cos φ, sin φ) deg: the planner's coordinates (continuous through θ = 0,
  where φ is free), `sheet_pose_ab`.
- `Rates`: the crank rates of a sheet motion, dq/da, dq/db, dq/ds (balance/kin.py IK Jacobian, through
  the sheet's pose map) on a (φ, θ, s) grid, trilinear between; `use(a, b, s, ȧ, ḃ, ṡ)` -> the largest
  crank rate over catching/machine.py's crank_rate (0.8 of the host's motor cap): ≤ 1 is within it.
  Where the IK does not close the grid reads NaN (-> infeasible). Built once per motion space (~10 s)
  and kept in ~/.cache/sp2-return/<signature>.npz.
- `geometry`: the plate frame of a sheet pose (normal, its top's origin in the world).
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

import numpy as np

from catching.machine import TRACK_MM, assets, crank_rate, ik

from . import nbrate

CACHE = Path.home() / ".cache" / "sp2-return"
SHEET = 1  # the sheets' code version (returning/sheet.py: its walk, constants and pose map): written into home.strike
# and checked here. Bump it whenever something would walk different sheets from the same assets (the SEARCH
# rule of CLAUDE.md: the signature only hashes the inputs); tests/test_return_core.py pins it to sheet.py's source.
RATES = 1  # the rate table's code version (_build, its grid): part of its cache key
TRACK_DEG = 0.2  # deg: a strike's tilt tracking error kept off the sheet's θ_max (the planner's own margin)
PHI_STEP, TH_STEP, S_STEP = 5.0, 1.5, 4.0  # the rate grid
RETURN_TH_MAX, S_LO, S_HI = 42.0, -64.0, 72.0


def tilt_n(a, b) -> np.ndarray:
    """(…, 3) the plate normal of tilt components (a, b) deg: θ = |(a, b)| from vertical toward φ = atan2(b, a)."""
    a, b = np.broadcast_arrays(np.asarray(a, float), np.asarray(b, float))
    th = np.radians(np.hypot(a, b))
    sc = np.where(th > 1e-12, np.sin(th) / np.where(th > 1e-12, th, 1.0), 1.0)  # sin θ / θ: smooth at 0
    return np.stack([sc * np.radians(a), sc * np.radians(b), np.cos(th)], -1)


def sheet_pose_ab(z_b, a, b, s) -> np.ndarray:
    """(…, 6) sheet poses of tilt components (a, b) deg and stroke s mm."""
    a, b, s = np.broadcast_arrays(*(np.asarray(x, float) for x in (a, b, s)))
    n = tilt_n(a, b)
    pitch = np.arcsin(n[..., 0])
    roll = np.arcsin(np.clip(-n[..., 1] / np.cos(pitch), -1, 1))
    return np.stack([s * n[..., 0], s * n[..., 1], z_b + s * n[..., 2], np.degrees(roll), np.degrees(pitch),
                     np.zeros_like(s)], -1)


def sheet_pose(z_b, theta, phi, s) -> np.ndarray:
    """(…, 6) poses on the sheets (returning/sheet.py pose, batched; θ, φ deg)."""
    ph = np.radians(np.asarray(phi, float))
    return sheet_pose_ab(z_b, theta * np.cos(ph), theta * np.sin(ph), s)


class Sheets:
    def __init__(self, ms: dict | None = None):
        ms = assets()[1] if ms is None else ms
        st = ms["home"].get("strike")
        run = "run `sh tools/lane.sh 8 uv run python -m returning.sheet` (npm run space's step)"
        if st is None:
            raise RuntimeError(f"motion_space.json has no home.strike (Return's sheets): {run}")
        if st.get("signature") != ms["signature"] or st.get("version") != SHEET:
            raise RuntimeError(f"motion_space.json home.strike was walked on another motion space or sheet code "
                               f"(signature {st.get('signature')}, version {st.get('version')} vs {SHEET}): {run}")
        self.z_b = st["z_b"]
        az = st["azimuths"]
        self.phis = np.array([a["phi"] for a in az])
        self.tmax = np.array([a["theta_max"] for a in az]) - TRACK_DEG
        nt = max(len(a["theta"]) for a in az)
        self.th = np.arange(nt) * st["theta_step"]
        self.lo = np.full((len(az), nt + 1), np.inf)  # a line past θ_max: nothing
        self.hi = np.full((len(az), nt + 1), -np.inf)
        for i, a in enumerate(az):
            k = len(a["theta"])
            self.lo[i, :k], self.hi[i, :k] = np.array(a["s_lo"]) + TRACK_MM, np.array(a["s_hi"]) - TRACK_MM
        self.step = st["theta_step"]

    def _one(self, i, theta, s):
        j = np.clip(np.floor(theta / self.step).astype(int), 0, self.lo.shape[1] - 2)
        lo = np.maximum(self.lo[i, j], self.lo[i, j + 1])
        hi = np.minimum(self.hi[i, j], self.hi[i, j + 1])
        return (theta <= self.tmax[i]) & (s >= lo) & (s <= hi)

    def inside(self, phi, theta, s) -> np.ndarray:
        phi, theta, s = np.broadcast_arrays(*(np.asarray(x, float) for x in (phi, theta, s)))
        d = 360.0 / len(self.phis)
        i0 = np.floor((phi % 360.0) / d).astype(int) % len(self.phis)
        i1 = (i0 + 1) % len(self.phis)
        return self._one(i0, theta, s) & self._one(i1, theta, s)

    def theta_max(self, phi) -> np.ndarray:
        d = 360.0 / len(self.phis)
        i0 = np.floor((np.asarray(phi, float) % 360.0) / d).astype(int) % len(self.phis)
        return np.minimum(self.tmax[i0], self.tmax[(i0 + 1) % len(self.phis)])


def _build(z_b: float) -> dict:
    phis = np.arange(0.0, 360.0, PHI_STEP)
    ths = np.arange(0.0, RETURN_TH_MAX + 1e-9, TH_STEP)
    ss = np.arange(S_LO, S_HI + 1e-9, S_STEP)
    D = np.full((len(phis), len(ths), len(ss), 3, 6), np.nan)  # dq/da, dq/db (rad/deg), dq/ds (rad/mm)
    h = 1e-3
    kin = ik()
    for i, ph in enumerate(phis):
        for j, th in enumerate(ths):
            a0, b0 = th * math.cos(math.radians(ph)), th * math.sin(math.radians(ph))
            for k, s in enumerate(ss):
                try:
                    J = kin.jacobian(sheet_pose_ab(z_b, a0, b0, s))
                except ValueError:
                    continue
                for d, (da, db, dd) in enumerate(((h, 0, 0), (0, h, 0), (0, 0, h))):
                    dp = (sheet_pose_ab(z_b, a0 + da, b0 + db, s + dd) - sheet_pose_ab(z_b, a0 - da, b0 - db, s - dd)) / (2 * h)
                    D[i, j, k, d] = J @ dp
    return {"phis": phis, "ths": ths, "ss": ss, "D": D}


class Rates:
    def __init__(self, z_b: float, sig: str):
        grid = "-".join(f"{x:g}" for x in (PHI_STEP, TH_STEP, S_STEP, RETURN_TH_MAX, S_LO, S_HI))
        f = CACHE / f"{sig}-{z_b:g}-{grid}-v{RATES}.npz"
        if f.exists():
            g = dict(np.load(f))
        else:
            g = _build(z_b)
            CACHE.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp.npz")  # parallel workers build it at once: each its own
            np.savez(tmp, **g)
            os.replace(tmp, f)  # the last one wins; every one is the same table
        self.phis, self.ths, self.ss, self.D = g["phis"], g["ths"], g["ss"], g["D"]
        self.key = (z_b, sig)
        self.rate = crank_rate()
        grids = (self.phis, self.ths, self.ss)
        self.g0 = np.array([g[0] for g in grids])
        self.gd = np.array([g[1] - g[0] for g in grids])
        self.gn = np.array([len(g) for g in grids], np.int64)
        self.D = np.ascontiguousarray(self.D)

    def __reduce__(self):  # pickled as its key (10 MB whole: catching/offtick.py sends a Planner every frame)
        return _rates, self.key

    def use(self, a, b, s, da, db, ds) -> np.ndarray:
        """Largest crank rate / the cap of sheet motions (ȧ, ḃ deg/s, ṡ mm/s) at (a, b, s); NaN off the grid
        or where the IK does not close (returning/nbrate.py)."""
        a, b, s, da, db, ds = np.broadcast_arrays(*(np.asarray(x, float) for x in (a, b, s, da, db, ds)))
        fa, fb, fs, fda, fdb, fds = (np.ascontiguousarray(x).reshape(-1) for x in (a, b, s, da, db, ds))
        return nbrate.use(self.D, self.g0, self.gd, self.gn, fa, fb, fs, fda, fdb, fds, self.rate).reshape(a.shape)


@lru_cache(maxsize=2)
def _rates(z_b: float, sig: str) -> Rates:
    return Rates(z_b, sig)


def rates(z_b: float) -> Rates:
    """The rate table of the motion space as catching/machine.py reads it now (a rebuild: a new one)."""
    return _rates(z_b, assets()[1]["signature"])


def geometry(center, z_b, a, b, s, top) -> tuple[np.ndarray, np.ndarray]:
    """(n (…, 3), plate top origin (…, 3) world mm) of sheet poses; `center` the platform center (world mm)
    at pose 0, `top` the plate top above the plate frame origin (mm)."""
    n = tilt_n(a, b)
    return n, np.asarray(center, float) + sheet_pose_ab(z_b, a, b, s)[..., :3] + top * n
