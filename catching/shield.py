"""The runtime safety layer of the Catch policy: `project(pose)`, every host tick, in training and at deploy.

What it enforces, in this order (the first that moves a pose is counted in the clip):
1. the reachable box: x, y, z (the plans' z range, catching/machine.py z_range); yaw locked at 0 (home.tilt is certified at yaw 0 only);
2. the certified tilt: the plate normal's angle from vertical (θ, toward its push φ) within a cap at the pose. `Envelope`, one
   interface: a table cap[z][azimuth][d][sector] whose certified reading is the least of the bracketing nodes and push sectors
   (catching/tiltcap.py `caps`, as claude/tilt-guard has it; catching/shieldkern.py cap_at). home.tilt (motion_space.json v2: per
   node, 8 push directions) is the table, its 8° ceiling a certified bound. That reading is a step function: a setpoint
   sliding over a cell border saw its tilt cut 1.99° → 0 in one tick (G1 review: ~1600°/s, a speed-limit trip). The shield
   enforces `under_envelope`'s cap instead (catching/shieldkern.py cap_under): ≤ the certified reading everywhere (conservative)
   and continuous, Lipschitz in x, y, z with L = drive_ratio (the drives' tilt rate over their translation rate at the speed
   cap: sliding at full speed never asks the tilt down faster than it can go) and in φ with L_PHI. Balance's cone at the
   certified home pose exactly (a point exception: a cliff) is not read; `cone()` is a cone everywhere, for a build without
   home.tilt. The roll and pitch are scaled together (θ down to the cap, φ kept); the real disk, never a box;
3. the joints: the IK closes (balance/kin.py, every leg) with each crank angle inside motion_space.json `crank`'s
   range, and every joint of every leg inside its swept range (space/limits.py joint_limits.json, partners included: the
   rod's R1/R2 stops: the plant's drives stall there, 64° behind their target, and break its saturation and following
   limits); else the pose is pulled toward the safe pose (the wait pose) along the line until it passes, and 2 is read
   again where it lands (the pull moves x, y, z: at most PASSES rounds, else the safe pose). `flag` mode
   (the fidelity gate's planner, which has no shield in the plant: nor the tilt cap of 2) leaves such a pose as it is and reports it: the env
   ends the episode once it has stood that way SAT_MS, as the stalled plant does. The clearance pairs are what
   home.tilt certifies off-axis: not checked here.
Training adds a small penalty for the clip (rl/catchenv.py); the action is never reshaped by anything else.

    shield = Shield(base)            # the certified region of this build
    out, clip = shield.project(poses)  # (n, 6) mm, deg -> the same, and the move's size (mm + 150·deg, as the cover's measure)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal, overload

import numpy as np

from balance.kin import CrankIK
from catching.machine import assets, z_range
from space.limits import Limits
from space.platform import Platform

from .machine import ASSETS
from .shieldkern import caps_under, caps_under_any, joints_ok, legs_ok, project_all, project_one, work

YAW_MAX = 0.0  # deg: home.tilt is certified at yaw 0 (catching needs no yaw): locked there; the task's workspace (CLAUDE.md ±20°) is not certified
L_PHI = 8.0  # deg of cap per rad of push direction: a cap change never outruns the normal's own swing at the 8° ceiling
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
    def cone(cap: float = CONE_CAP, zr: tuple[float, float] | None = None, dmax: float = 200.0, pad: float = 50.0) -> Envelope:
        """The cone everywhere in z range zr (default: the plans') and within dmax of the axis; the grid runs `pad` mm past both
        (the shield's cap reaches 0 at the grid's outer nodes: catching/shieldkern.py cap_under) on 10 mm steps."""
        zr = zr or z_range()
        zs, ds = np.arange(zr[0] - pad, zr[1] + pad + 10.0, 10.0), np.arange(0.0, dmax + pad + 10.0, 10.0)
        return Envelope(zs, np.array([0.0, 180.0]), ds, np.full((len(zs), 2, len(ds), 1), float(cap)))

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


def drive_ratio(base) -> float:
    """deg/mm: the drives' tilt rate over their translation rate at the crank speed cap (host/machine.py RPM_MAX), about `base`:
    the slowest tilt (roll, pitch) over the fastest translation (x, y, z). The cap's Lipschitz bound in x, y, z: a setpoint moving
    at the drives' full speed never asks the tilt to fall faster than the drives can tilt."""
    from host.machine import RPM_MAX

    rig, _ = assets()
    J = CrankIK(rig).jacobian(np.asarray(base, float))  # rad per mm / deg
    w = RPM_MAX / rig["gearbox"]["ratio"] * 2 * np.pi / 60  # crank rad/s
    rate = w / np.abs(J).max(0)  # per pose axis: mm/s or deg/s at the cap
    return float(min(rate[3], rate[4]) / max(rate[0], rate[1], rate[2]))


def under_envelope(env: Envelope, L: float, l_phi: float | None = None) -> np.ndarray:
    """The node grid V (nz, naz, nd, S) catching/shieldkern.py cap_under reads: each node the least cap of every node within one step
    (so every cell's corners are ≤ its least-of-brackets cap: multilinear reads inside it stay ≤ cap_at), 0 on the outer z and d
    nodes (the cap is 0 outside the table), the d = 0 nodes one value (one point), then relaxed until along every grid edge
    |ΔV| ≤ L·(its length, mm) and across push sectors ≤ l_phi·(their spacing, rad): Lipschitz, and still ≤ the table."""
    l_phi = L_PHI if l_phi is None else l_phi  # (read at the call: catching/ceiling.py's screen moves it)
    c = np.asarray(env.cap, float)
    nz, na, nd, S = c.shape
    v = c.copy()
    for ax, wrap in ((0, False), (1, True), (2, False)):
        lo, hi = np.roll(v, 1, ax), np.roll(v, -1, ax)
        if not wrap:  # no neighbour past the ends
            idx: list[int | slice] = [slice(None)] * 4
            idx[ax] = 0
            lo[tuple(idx)] = v[tuple(idx)]
            idx[ax] = -1
            hi[tuple(idx)] = v[tuple(idx)]
        v = np.minimum(v, np.minimum(lo, hi))
    v[0], v[-1], v[:, :, -1] = 0.0, 0.0, 0.0
    v[:, :, 0] = v[:, :, 0].min(1, keepdims=True)
    az = np.radians(env.azs)
    pts = np.stack(np.broadcast_arrays(env.zs[:, None, None], (env.ds[None, None, :] * np.cos(az)[None, :, None]),
                                       (env.ds[None, None, :] * np.sin(az)[None, :, None])), -1)  # (nz, na, nd, 3) z, x, y
    offs = [(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1) if (i, j, k) != (0, 0, 0)]
    dphi = l_phi * 2 * np.pi / S
    for _ in range(10000):
        old = v.copy()
        for o in offs:  # v[n] ≤ v[n + o] + L·|n − (n + o)| for every node with that neighbour
            src = np.roll(v, (-o[0], -o[1], -o[2]), (0, 1, 2))
            dist = np.linalg.norm(np.roll(pts, (-o[0], -o[1], -o[2]), (0, 1, 2)) - pts, axis=-1)
            valid = np.ones((nz, na, nd), bool)
            if o[0] == 1:
                valid[-1] = False
            elif o[0] == -1:
                valid[0] = False
            if o[2] == 1:
                valid[:, :, -1] = False
            elif o[2] == -1:
                valid[:, :, 0] = False
            v = np.where(valid[..., None], np.minimum(v, src + L * dist[..., None]), v)
        v = np.minimum(v, np.minimum(np.roll(v, 1, 3), np.roll(v, -1, 3)) + dphi)
        if np.array_equal(v, old):
            return np.ascontiguousarray(v)
    raise RuntimeError("under_envelope did not converge")


class Shield:
    """`project` over poses (n, 6), mm and deg, pose order x y z roll pitch yaw."""

    def __init__(self, base, envelope: Envelope | None = None, yaw_max: float = YAW_MAX, flag: bool = False, L: float | None = None):
        """L: the cap's Lipschitz bound in x, y, z (deg/mm; default drive_ratio(base))."""
        rig, ms = assets()
        ik = CrankIK(rig)
        self.base = np.asarray(base, float)
        self.env = envelope or default_envelope()
        self.L = drive_ratio(self.base) if L is None else float(L)
        self.V = under_envelope(self.env, self.L)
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
        if not legs_ok(self.base, self.G):
            raise ValueError(f"the safe pose {self.base.tolist()} is itself past a rod joint's stop")

    def args(self) -> tuple:
        """catching/shieldkern.py project_one's arguments after the pose (ws and out excepted)."""
        e = self.env
        return (self.base, self.lim, np.ascontiguousarray(e.zs), np.ascontiguousarray(e.azs), np.ascontiguousarray(e.ds), self.V, self.center,
                self.K, self.sel, self.lo, self.hi, self.G)

    def cap_any(self, poses: np.ndarray) -> np.ndarray:
        """deg, (n,): the cap the shield enforces at each pose's x, y, z toward the least push (what a plan at that pose can count on)."""
        p = np.ascontiguousarray(np.atleast_2d(poses), float)
        out = np.empty(len(p))
        e = self.env
        caps_under_any(p, np.ascontiguousarray(e.zs), np.ascontiguousarray(e.azs), np.ascontiguousarray(e.ds), self.V, out)  # pyright: ignore[reportCallIssue]
        return out

    def cap_dir(self, poses: np.ndarray, phis: np.ndarray) -> np.ndarray:
        """deg, (n,): the cap the shield enforces at each pose's x, y, z toward push direction `phis` (rad, the plate normal's azimuth)."""
        p = np.ascontiguousarray(np.atleast_2d(poses), float)
        out = np.empty(len(p))
        e = self.env
        caps_under(p, np.ascontiguousarray(np.broadcast_to(phis, (len(p),)), float), np.ascontiguousarray(e.zs), np.ascontiguousarray(e.azs),
                   np.ascontiguousarray(e.ds), self.V, out)  # pyright: ignore[reportCallIssue]
        return out

    def project1(self, pose: np.ndarray) -> tuple[np.ndarray, float]:
        """One pose, serially (no thread launch: the host's per-tick call), its scratch kept -> (projected (6,), the clip's size)."""
        if not hasattr(self, "_one"):
            self._one = (self.args(), work(), np.empty(7))
        args, ws, out = self._one
        c = project_one(np.ascontiguousarray(pose, float), *args, ws, out)  # pyright: ignore[reportCallIssue]  # numba dispatcher
        return out[:6].copy(), float(c)

    @overload
    def project(self, poses: np.ndarray, bad: Literal[False] = False) -> tuple[np.ndarray, np.ndarray]: ...
    @overload
    def project(self, poses: np.ndarray, bad: Literal[True]) -> tuple[np.ndarray, np.ndarray, np.ndarray]: ...
    def project(self, poses: np.ndarray, bad: bool = False):
        """(projected (n, 6), the clip's size (n,): mm + ρ·rad, 0 when the pose was inside); with `bad`, a third: 1 where flag mode left
        the pose outside the joints."""
        p = np.ascontiguousarray(np.atleast_2d(poses), float)
        out, clip = np.empty((len(p), 7)), np.empty(len(p))
        project_all(p, *self.args(), out, clip)  # pyright: ignore[reportCallIssue]  # numba dispatcher: arity unknown to the checker
        return (out[:, :6], clip, out[:, 6]) if bad else (out[:, :6], clip)
