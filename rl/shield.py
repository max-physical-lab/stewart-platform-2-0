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
from dataclasses import dataclass, field
from typing import Literal, overload

import numpy as np

from balance.kin import CrankIK
from catching.machine import assets, z_range
from space.limits import Limits
from space.platform import Platform

from .law import ASSETS
from .shieldkern import joints_ok, project_all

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

    @overload
    def project(self, poses: np.ndarray, bad: Literal[False] = False) -> tuple[np.ndarray, np.ndarray]: ...
    @overload
    def project(self, poses: np.ndarray, bad: Literal[True]) -> tuple[np.ndarray, np.ndarray, np.ndarray]: ...
    def project(self, poses: np.ndarray, bad: bool = False):
        """(projected (n, 6), the clip's size (n,): mm + ρ·rad, 0 when the pose was inside); with `bad`, a third: 1 where flag mode left
        the pose outside the joints."""
        p = np.ascontiguousarray(np.atleast_2d(poses), float)
        out, clip = np.empty((len(p), 7)), np.empty(len(p))
        project_all(p, self.base, self.lim, *self.env.args(), self.center, self.K, self.sel, self.lo, self.hi, self.G, out, clip)  # pyright: ignore[reportCallIssue]  # numba dispatcher: arity unknown to the checker
        return (out[:, :6], clip, out[:, 6]) if bad else (out[:, :6], clip)
