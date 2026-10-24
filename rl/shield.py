"""The runtime safety layer of the Catch policy: `project(pose)`, every host tick, in training and at deploy.

What it enforces, in this order (the first that moves a pose is counted in the clip):
1. the reachable box: x, y, z (the plans' z range, catching/machine.py z_range) and yaw within their limits;
2. the certified tilt: the plate normal's angle from vertical (θ, toward its push φ) within the envelope's cap at the
   pose — `Envelope`, one interface: a table cap[z][azimuth][d][sector] read as the least of the bracketing nodes and
   push sectors, never interpolated (catching/tiltcap.py `caps`, as claude/tilt-guard has it). home.tilt (motion_space.json
   v2: per node, 8 push directions) is the table, its 8° ceiling a certified bound (the table proves no more); only at the
   certified home pose exactly (x, y, z of home.pose) does Balance's cone apply (CONE_CAP 11.27°, balance/cone.py). `cone()`
   is that cone alone at every z, d (no table), for a build without home.tilt. The roll and pitch are
   scaled together (θ down to the cap, φ kept); the real disk, never a box on roll and pitch;
3. the joints: the IK closes (balance/kin.py, every leg) with each crank angle inside motion_space.json `crank`'s
   range, and every joint of every leg inside its swept range (space/limits.py joint_limits.json, partners included: the
   rod's R1/R2 stops: the plant's drives stall there, 64° behind their target, and break its saturation and following
   limits); else the pose is pulled toward the safe pose (the wait pose) along the line until it passes. `flag` mode
   (the fidelity gate's planner, which has no shield in the plant) leaves such a pose as it is and reports it: the env
   ends the episode once it has stood that way SAT_MS, as the stalled plant does. The clearance pairs are what
   home.tilt certifies off-axis: not checked here.
Training adds a small penalty for the clip (rl/catchenv.py); the action is never reshaped by anything else.

    shield = Shield(base)            # the certified region of this build
    out, clip = shield.project(poses)  # (n, 6) mm, deg -> the same, and the move's size (mm + 150·deg, as the cover's measure)
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numba
import numpy as np

from balance.kin import CrankIK
from balance.kinkernel import _core
from catching.machine import assets, z_range
from source.jitcache import fresh
from space.ik import solve_legs
from space.ikpose import targets
from space.limits import Limits, _any as ranges_violated
from space.platform import Platform

from .law import ASSETS

fresh(__file__)

RHO = 150.0  # mm per rad of the cover's measure m(d) = |d_xyz| + ρ·Σ|d_angle| (motion_space.json err.rho), here per deg below
YAW_MAX = 20.0  # deg: the task's workspace yaw (CLAUDE.md: ±20°); the machine reaches ±55
SECTOR_TOL = 1.0  # deg of push azimuth (catching/tiltcap.py)
HOME_TOL = 1e-6  # mm (catching/tiltcap.py)
CONE_CAP = 11.27  # deg: balance/cone.py certify_cone cap_certified, golf, E/CLEAR 1.5/1.5 (docs/rl.md)


@dataclass(frozen=True)
class Envelope:
    """The certified tilt as a table: cap (nz, naz, nd, S) deg, at z `zs`, azimuths `azs` (deg, uniform, wrapping), distances
    `ds` (mm) from the centre line, S push sectors."""
    zs: np.ndarray
    azs: np.ndarray
    ds: np.ndarray
    cap: np.ndarray
    hm: np.ndarray = field(default_factory=lambda: np.full(4, np.nan))  # the certified home pose x, y, z and the cap there (NaN: none)

    @staticmethod
    def cone(cap: float = CONE_CAP, zr: tuple[float, float] | None = None, dmax: float = 200.0) -> Envelope:
        zr = zr or z_range()
        return Envelope(np.array(zr, float), np.array([0.0, 180.0]), np.array([0.0, dmax]), np.full((2, 2, 2, 1), float(cap)))

    @staticmethod
    def from_motion_space(ms: dict) -> Envelope:
        """home.tilt (catching/tiltreach.py): z, az, d, cap [z][az][d][sector], never read above its cap_max (the 8° is all the
        table proves); the certified home pose itself (home.pose's x, y, z, exactly) reads Balance's cone, CONE_CAP."""
        t = ms["home"]["tilt"]
        cap = np.minimum(np.asarray(t["cap"], float), float(t["cap_max"]))
        hm = np.array([*map(float, ms["home"]["pose"][:3]), CONE_CAP])
        return Envelope(np.asarray(t["z"], float), np.asarray(t["az"], float), np.asarray(t["d"], float), cap, hm)

    def args(self) -> tuple:
        return (np.ascontiguousarray(self.zs), np.ascontiguousarray(self.azs), np.ascontiguousarray(self.ds),
                np.ascontiguousarray(self.cap), np.ascontiguousarray(self.hm))


def default_envelope() -> Envelope:
    """The envelope in force: home.tilt of this build's motion space (the cone where it has none)."""
    ms = assets()[1]
    return Envelope.from_motion_space(ms) if "tilt" in ms["home"] else Envelope.cone()


@numba.njit(cache=True, inline="always")
def lean(roll, pitch):
    """(θ deg, φ rad): the plate normal n = (sin p, −sin r·cos p)'s angle from vertical and its push direction."""
    r, p = roll * math.pi / 180, pitch * math.pi / 180
    n0, n1 = math.sin(p), -math.sin(r) * math.cos(p)
    return math.degrees(math.asin(min(math.hypot(n0, n1), 1.0))), math.atan2(n1, n0)


@numba.njit(cache=True)
def cap_at(x, y, z, phi, zs, azs, ds, cap, hm):
    """deg: the certified tilt at (x, y, z) toward push φ: the least of the bracketing nodes and push sectors (the pose's own, and its
    neighbour within SECTOR_TOL of the border), never interpolated (catching/tiltcap.py `caps`, claude/tilt-guard's rule); 0 outside the
    table; at the certified home pose exactly (hm: x, y, z, HOME_TOL) the cone's cap."""
    nz, na, nd, S = cap.shape
    if abs(x - hm[0]) <= HOME_TOL and abs(y - hm[1]) <= HOME_TOL and abs(z - hm[2]) <= HOME_TOL:
        return hm[3]
    d = math.hypot(x, y)
    if z < zs[0] or z > zs[nz - 1] or d > ds[nd - 1]:
        return 0.0
    i = min(max(np.searchsorted(zs, z) - 1, 0), nz - 2)
    astep = azs[1] - azs[0]
    j = int((math.degrees(math.atan2(y, x)) % 360.0) // astep) % na
    k0 = min(max(np.searchsorted(ds, d, side="right") - 1, 0), nd - 1)  # pyright: ignore[reportArgumentType]  # numba: int64 scalar
    k1 = min(k0 + (1 if d > ds[k0] else 0), nd - 1)
    f = phi / (2 * math.pi / S)
    s0 = int(math.floor(f))
    fr, tol = f - s0, math.radians(SECTOR_TOL) / (2 * math.pi / S)
    sn = (s0 - 1 if fr < tol else s0 + 1 if fr > 1 - tol else s0) % S
    s0 = s0 % S
    out = np.inf
    for a in (i, i + 1):
        for b in (j, (j + 1) % na):
            for k in (k0, k1):
                out = min(out, cap[a, b, k, s0], cap[a, b, k, sn])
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
def legs_ok(pose, G):
    """Every leg's joint vector at the pose closes (space/ik.py, the tracked branch from the home joints) and every joint is
    inside its swept range (space/limits.py `_any`: the table and its partners)."""
    center, MR, Mt, P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, branch, prev, rows, slack, _flag = G
    Rp, tp, Rt, tt = np.empty((1, 3, 3)), np.empty((1, 3)), np.empty((1, 6, 3, 3)), np.empty((1, 6, 3))
    targets(pose.reshape(1, 6), center, MR, Mt, Rp, tp, Rt, tt)
    q, ok, br, flip, res = np.empty((1, 6, 6)), np.empty((1, 6), np.bool_), np.empty((1, 6), np.int64), np.empty((1, 6), np.bool_), np.empty((1, 6, 3))
    solve_legs(P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, Rt, tt, prev, branch, q, ok, br, flip, res)
    for i in range(6):
        if not ok[0, i]:
            return False
    return not ranges_violated(q[0], slack, False, rows, True)


@numba.njit(cache=True)
def project_one(pose, base, lim, zs, azs, ds, cap, hm, center, K, sel, lo, hi, G, out):
    """pose (6) -> out (7: the pose, then 1 where `flag` mode left a pose outside the joints) and the clip's size.
    lim: x, y, z lo/hi, yaw max."""
    cand, ok = np.empty((2, K.shape[0])), np.empty(K.shape[0], np.bool_)
    for i in range(6):
        out[i] = pose[i]
    out[6] = 0.0
    out[0] = min(max(out[0], lim[0]), lim[1])
    out[1] = min(max(out[1], lim[2]), lim[3])
    out[2] = min(max(out[2], lim[4]), lim[5])
    out[5] = min(max(out[5], -lim[6]), lim[6])
    th, phi = lean(out[3], out[4])
    c = cap_at(out[0], out[1], out[2], phi, zs, azs, ds, cap, hm)
    if th > c:  # the tilt scaled (roll and pitch together: φ kept) to the cap, read again where it lands
        r0, p0 = out[3], out[4]
        a, b = 0.0, 1.0
        for _ in range(24):
            m = 0.5 * (a + b)
            t, ph = lean(r0 * m, p0 * m)
            if t <= cap_at(out[0], out[1], out[2], ph, zs, azs, ds, cap, hm):
                a = m
            else:
                b = m
        out[3], out[4] = r0 * a, p0 * a
    x = out[:6]
    if G[18][0] == 1:  # flag mode: reported, left as it is
        if not (joints_ok(x, center, K, sel, lo, hi, cand, ok) and legs_ok(x, G)):
            out[6] = 1.0
    elif not (joints_ok(x, center, K, sel, lo, hi, cand, ok) and legs_ok(x, G)):  # pulled to the safe pose along the line
        p1 = out[:6].copy()
        a, b = 0.0, 1.0
        for _ in range(24):
            m = 0.5 * (a + b)
            q = base + m * (p1 - base)
            if joints_ok(q, center, K, sel, lo, hi, cand, ok) and legs_ok(q, G):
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
def project_all(poses, base, lim, zs, azs, ds, cap, hm, center, K, sel, lo, hi, G, out, clip):
    for e in numba.prange(poses.shape[0]):
        clip[e] = project_one(poses[e], base, lim, zs, azs, ds, cap, hm, center, K, sel, lo, hi, G, out[e])
    return out


class Shield:
    """`project` over poses (n, 6), mm and deg, pose order x y z roll pitch yaw."""

    def __init__(self, base, envelope: Envelope | None = None, yaw_max: float = YAW_MAX, flag: bool = False):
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
        cat = json.loads((ASSETS / "catalog.json").read_text())
        P = Platform(rig)
        lim = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), rig, cat)
        self.G = (P.center, *P.mounts, *P.legs._args(), np.ascontiguousarray(P.branches, np.int64), np.ascontiguousarray(P.home_q[None], float),
                  lim._rows, np.zeros((6, 6)), np.array([1 if flag else 0], np.int64))
        if not joints_ok(self.base, self.center, self.K, self.sel, self.lo, self.hi, np.empty((2, 6)), np.empty(6, np.bool_)):
            raise ValueError(f"the safe pose {self.base.tolist()} is itself outside the joints' range")

    def project(self, poses: np.ndarray, bad: bool = False):
        """(projected (n, 6), the clip's size (n,): mm + ρ·rad, 0 when the pose was inside); with `bad`, a third: 1 where flag mode left
        the pose outside the joints."""
        p = np.ascontiguousarray(np.atleast_2d(poses), float)
        out, clip = np.empty((len(p), 7)), np.empty(len(p))
        project_all(p, self.base, self.lim, *self.env.args(), self.center, self.K, self.sel, self.lo, self.hi, self.G, out, clip)  # pyright: ignore[reportCallIssue]  # numba dispatcher: arity unknown to the checker
        return (out[:, :6], clip, out[:, 6]) if bad else (out[:, :6], clip)
