"""The runtime safety layer of the Catch policy: `project(pose)`, every host tick, in training and at deploy.

What it enforces, in this order (the first that moves a pose is counted in the clip):
1. the reachable box: x, y, z (the plans' z range, catching/machine.py z_range) and yaw within their limits;
2. the certified tilt: the plate normal's angle from vertical (θ, toward its push φ) within the envelope's cap at the
   pose — `Envelope`, one interface: a table cap[z][azimuth][d][sector] read as the least of the bracketing nodes
   (catching/tiltcap.py `caps`' rule). `cone()` is today's: balance/cone.py certify_cone's cap_certified (11.27°) at
   every z and d (the certificate is about the pivot-turn family from home, not off-axis poses: interim). Swapping in
   claude/catch-limits' home.tilt is `Envelope.from_motion_space(ms)`; the kernel is the same. The roll and pitch are
   scaled together (θ down to the cap, φ kept); the real disk, never a box on roll and pitch;
3. the joints: the IK closes (balance/kin.py, every leg) with each crank angle inside motion_space.json `crank`'s
   range; else the pose is pulled toward the safe pose (the wait pose) along the line until it passes. The rod-joint
   stops (R1, R2: joint_limits.json) and the clearance pairs are what home.tilt certifies off-axis: not checked here.
Training adds a small penalty for the clip (rl/catchenv.py); the action is never reshaped by anything else.

    shield = Shield(base)            # the certified region of this build
    out, clip = shield.project(poses)  # (n, 6) mm, deg -> the same, and the move's size (mm + 150·deg, as the cover's measure)
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numba
import numpy as np

from balance.kin import CrankIK
from balance.kinkernel import _core
from catching.machine import assets, z_range
from source.jitcache import fresh

fresh(__file__)

RHO = 150.0  # mm per rad of the cover's measure m(d) = |d_xyz| + ρ·Σ|d_angle| (motion_space.json err.rho), here per deg below
YAW_MAX = 20.0  # deg: the task's workspace yaw (CLAUDE.md: ±20°); the machine reaches ±55
CONE_CAP = 11.27  # deg: balance/cone.py certify_cone cap_certified, golf, E/CLEAR 1.5/1.5 (docs/rl.md)


@dataclass(frozen=True)
class Envelope:
    """The certified tilt as a table: cap (nz, naz, nd, S) deg, at z `zs`, azimuths `azs` (deg, uniform, wrapping), distances
    `ds` (mm) from the centre line, S push sectors."""
    zs: np.ndarray
    azs: np.ndarray
    ds: np.ndarray
    cap: np.ndarray

    @staticmethod
    def cone(cap: float = CONE_CAP, zr: tuple[float, float] | None = None, dmax: float = 200.0) -> Envelope:
        zr = zr or z_range()
        return Envelope(np.array(zr, float), np.array([0.0, 180.0]), np.array([0.0, dmax]), np.full((2, 2, 2, 1), float(cap)))

    @staticmethod
    def from_motion_space(ms: dict) -> Envelope:
        """home.tilt (catching/tiltreach.py): z, az, d, cap [z][az][d][sector]."""
        t = ms["home"]["tilt"]
        return Envelope(np.asarray(t["z"], float), np.asarray(t["az"], float), np.asarray(t["d"], float), np.asarray(t["cap"], float))

    def args(self) -> tuple:
        return (np.ascontiguousarray(self.zs), np.ascontiguousarray(self.azs), np.ascontiguousarray(self.ds),
                np.ascontiguousarray(self.cap))


def default_envelope() -> Envelope:
    """The envelope in force: the cone until home.tilt merges (then: Envelope.from_motion_space(assets()[1]))."""
    return Envelope.cone()


@numba.njit(cache=True, inline="always")
def lean(roll, pitch):
    """(θ deg, φ rad): the plate normal n = (sin p, −sin r·cos p)'s angle from vertical and its push direction."""
    r, p = roll * math.pi / 180, pitch * math.pi / 180
    n0, n1 = math.sin(p), -math.sin(r) * math.cos(p)
    return math.degrees(math.asin(min(math.hypot(n0, n1), 1.0))), math.atan2(n1, n0)


@numba.njit(cache=True)
def cap_at(x, y, z, phi, zs, azs, ds, cap):
    """deg: the certified tilt at (x, y, z) toward push φ: the least of the bracketing nodes; 0 outside the table."""
    nz, na, nd, S = cap.shape
    d = math.hypot(x, y)
    if z < zs[0] or z > zs[nz - 1] or d > ds[nd - 1]:
        return 0.0
    i = min(max(np.searchsorted(zs, z) - 1, 0), nz - 2)
    astep = azs[1] - azs[0]
    j = int((math.degrees(math.atan2(y, x)) % 360.0) // astep) % na
    k0 = min(max(np.searchsorted(ds, d, side="right") - 1, 0), nd - 1)  # pyright: ignore[reportArgumentType]  # numba: int64 scalar
    k1 = min(k0 + (1 if d > ds[k0] else 0), nd - 1)
    s = int(math.floor(phi / (2 * math.pi / S))) % S
    out = np.inf
    for a in (i, i + 1):
        for b in (j, (j + 1) % na):
            for k in (k0, k1):
                out = min(out, cap[a, b, k, s])
    return out


@numba.njit(cache=True)
def joints_ok(pose, center, K, sel, lo, hi, cand, ok):
    """Every leg closes and each crank angle (rad) is inside [lo, hi]."""
    _core(pose, center, K, cand, ok)
    for i in range(K.shape[0]):
        if not ok[i]:
            return False
        q = cand[sel[i], i]
        if q < lo[i] or q > hi[i]:
            return False
    return True


@numba.njit(cache=True)
def project_one(pose, base, lim, zs, azs, ds, cap, center, K, sel, lo, hi, out):
    """pose (6) -> out (6) and the clip's size. lim: x, y, z lo/hi, yaw max."""
    cand, ok = np.empty((2, K.shape[0])), np.empty(K.shape[0], np.bool_)
    for i in range(6):
        out[i] = pose[i]
    out[0] = min(max(out[0], lim[0]), lim[1])
    out[1] = min(max(out[1], lim[2]), lim[3])
    out[2] = min(max(out[2], lim[4]), lim[5])
    out[5] = min(max(out[5], -lim[6]), lim[6])
    th, phi = lean(out[3], out[4])
    c = cap_at(out[0], out[1], out[2], phi, zs, azs, ds, cap)
    if th > c:  # the tilt scaled (roll and pitch together: φ kept) to the cap, read again where it lands
        r0, p0 = out[3], out[4]
        a, b = 0.0, 1.0
        for _ in range(24):
            m = 0.5 * (a + b)
            t, ph = lean(r0 * m, p0 * m)
            if t <= cap_at(out[0], out[1], out[2], ph, zs, azs, ds, cap):
                a = m
            else:
                b = m
        out[3], out[4] = r0 * a, p0 * a
    if not joints_ok(out, center, K, sel, lo, hi, cand, ok):  # pulled to the safe pose along the line
        p1 = out.copy()
        a, b = 0.0, 1.0
        for _ in range(24):
            m = 0.5 * (a + b)
            q = base + m * (p1 - base)
            if joints_ok(q, center, K, sel, lo, hi, cand, ok):
                a = m
            else:
                b = m
        for i in range(6):
            out[i] = base[i] + a * (p1[i] - base[i])
    d = 0.0
    for i in range(3):
        d += abs(out[i] - pose[i])
    for i in range(3, 6):
        d += RHO * math.radians(abs(out[i] - pose[i]))
    return d


@numba.njit(cache=True, parallel=True, nogil=True)
def project_all(poses, base, lim, zs, azs, ds, cap, center, K, sel, lo, hi, out, clip):
    for e in numba.prange(poses.shape[0]):
        clip[e] = project_one(poses[e], base, lim, zs, azs, ds, cap, center, K, sel, lo, hi, out[e])
    return out


class Shield:
    """`project` over poses (n, 6), mm and deg, pose order x y z roll pitch yaw."""

    def __init__(self, base, envelope: Envelope | None = None, yaw_max: float = YAW_MAX):
        rig, ms = assets()
        ik = CrankIK(rig)
        self.base = np.asarray(base, float)
        self.env = envelope or default_envelope()
        ex = ms["extents"]
        zlo, zhi = z_range()
        self.lim = np.array([ex[0]["min"], ex[0]["max"], ex[1]["min"], ex[1]["max"], zlo, zhi, yaw_max])
        self.center, self.K, self.sel = ik.center, ik._K, ik.branch.astype(np.int64)
        cr = np.radians([[c["min"], c["max"]] for c in ms["crank"]])
        self.lo, self.hi = np.ascontiguousarray(cr[:, 0]), np.ascontiguousarray(cr[:, 1])
        if not joints_ok(self.base, self.center, self.K, self.sel, self.lo, self.hi, np.empty((2, 6)), np.empty(6, np.bool_)):
            raise ValueError(f"the safe pose {self.base.tolist()} is itself outside the joints' range")

    def project(self, poses: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(projected (n, 6), the clip's size (n,): mm + ρ·rad, 0 when the pose was inside)."""
        p = np.ascontiguousarray(np.atleast_2d(poses), float)
        out, clip = np.empty_like(p), np.empty(len(p))
        project_all(p, self.base, self.lim, *self.env.args(), self.center, self.K, self.sel, self.lo, self.hi, out, clip)  # pyright: ignore[reportCallIssue]  # numba dispatcher: arity unknown to the checker
        return out, clip
