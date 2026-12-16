"""The platform with its IK branch (the pages draw from its joints, CLAUDE.md rule 6;
its numba kernels and kin/crank.py CrankIK are pinned to agree: tests/test_fk_ik_pins.py) and where every part is at a solved pose
(web/shared/kin/placement.js composes the same from the joints).

Platform.solve(pose) walks from the last solved pose: a step that would turn
any joint more than MAX_JOINT_STEP, or pass a crank close to its branch
point (`flip`), is halved (MAX_DEPTH times, then those legs fail: `jump`).
Transactional: a failed solve leaves the tracked state as it was.

A placement State holds one transform per slot — 0 the frame, 1 the plate,
2 + 6·leg + k the leg's chain body k (crank … mount), then each gearbox
pulley group — and Placement maps every part id to its slot.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from . import ikpose, ikwalk, nbgeom
from .legkin import MAX_DEPTH, MAX_JOINT_STEP, Legs, compose, mv, pose_T
from kin.crank import ZERO
from core.angle import wrap
from core.rig import zero_placement_of

I3 = np.eye(3)


def _T(spec) -> tuple:
    return np.array(spec["R"], float).reshape(3, 3), np.array(spec["t"], float)


class Report:
    """A solve: ok, Tp (the plate's pose transform), q 6×6 rad (the kept
    state where not ok), legs_ok and jump (6 bool: failed on a branch
    jump); plate (Tp·home), mounts (R 6×3×3, t 6×3) and bodies (forward(q):
    R 6×6×3×3, t 6×6×3) computed when asked."""

    def __init__(self, platform, ok, Tp, q, legs_ok, jump):
        self._p, self.ok, self.Tp, self.q, self.legs_ok, self.jump = platform, ok, Tp, q, legs_ok, jump
        self._bodies = None

    @property
    def plate(self) -> tuple:
        return compose(self.Tp, self._p.home)

    @property
    def mounts(self) -> tuple:
        return compose((self.Tp[0][None], self.Tp[1][None]), self._p.mounts)

    @property
    def bodies(self) -> tuple:
        if self._bodies is None:
            self._bodies = self._p.legs.forward(self.q)
        return self._bodies

    @property
    def crank_deg(self):
        return np.degrees(self.q[:, 0])


class Platform:
    def __init__(self, rig: dict):
        self.rig = rig
        self.legs = Legs(rig)
        self.joints = [[j["name"] for j in g["joints"]] for g in rig["legs"]]  # A Rc R1 Rr R2 R3, each leg
        self.center = np.array(rig["platform"]["center"], float)
        self.home = _T(zero_placement_of(rig))
        M = [_T(g["mount"]) for g in rig["legs"]]
        self.mounts = np.ascontiguousarray([m[0] for m in M]), np.ascontiguousarray([m[1] for m in M])
        first = self._attempt(ZERO, np.zeros((6, 6)), None)
        if not first[1]["ok"].all():
            raise RuntimeError("pose zero does not close every leg")
        self.home_q, self.branches = first[1]["q"].copy(), first[1]["branch"].copy()
        self.args = (*self.legs._args(), self.center, *self.mounts, self.branches)
        self.depth = MAX_DEPTH  # the walk's stack is sized for it
        self._work = ikwalk.scratch(self.depth)
        self.reset()

    def _attempt(self, pose, prev, branches):
        pose = np.asarray(pose, float)
        flat = np.ascontiguousarray(pose.reshape(-1, 6))
        B = len(flat)
        Rp, tp, Rt, tt = np.empty((B, 3, 3)), np.empty((B, 3)), np.empty((B, 6, 3, 3)), np.empty((B, 6, 3))
        ikpose.targets(flat, self.center, *self.mounts, Rp, tp, Rt, tt)
        lead = pose.shape[:-1]
        Tp = Rp.reshape(lead + (3, 3)), tp.reshape(lead + (3,))
        return Tp, self.legs.solve((Rt.reshape(lead + (6, 3, 3)), tt.reshape(lead + (6, 3))), prev, branches)

    def reset(self) -> None:
        self.qs, self._last = self.home_q.copy(), ZERO.copy()

    def save(self) -> tuple:
        return self.qs.copy(), self._last.copy()

    def restore(self, s: tuple) -> None:
        self.qs, self._last = s[0].copy(), s[1].copy()

    def last(self) -> np.ndarray:
        return self._last.copy()

    def last_q(self) -> np.ndarray:
        return self.qs.copy()

    def _report(self, ok, Tp, legs_ok, jump) -> Report:
        return Report(self, ok, Tp, self.qs.copy(), legs_ok, jump)

    def _bad(self, r):
        return r["flip"] | (np.abs(wrap(r["q"] - self.qs)).max(-1) > MAX_JOINT_STEP)

    def solve(self, pose) -> Report:
        pose = np.ascontiguousarray(pose, float)
        qs, last, ok, jump, Tp = (
            self.qs.copy(),
            self._last.copy(),
            np.empty(6, bool),
            np.empty(6, bool),
            (np.empty((3, 3)), np.empty(3)),
        )
        if ikwalk.walk(*self.args, pose, last, qs, MAX_JOINT_STEP, self.depth, ok, jump, *Tp, self._work):
            self.qs, self._last = qs, last
            return self._report(True, Tp, np.ones(6, bool), np.zeros(6, bool))
        return self._report(False, pose_T(self._last, self.center), ok, jump)  # the tracked state as it was

    def solve_ball(self, poses) -> Ball:
        """solve_many as arrays, up to the first pose that does not solve
        (space/error.py slack stops there). The state is left as it was."""
        poses = np.asarray(poses, float)
        if poses.ndim != 2 or poses.shape[1] != 6:
            raise ValueError(f"solve_ball: want n×6 poses, got shape {poses.shape}")
        s0, (Tp, r) = self.save(), self._attempt(poses, self.qs, self.branches)
        q, ok, bad, fail = r["q"], r["ok"].all(-1), self._bad(r).any(-1), None
        for n in np.flatnonzero(~ok | bad):
            if not ok[n]:
                fail = (int(n), r["ok"][n], np.zeros(6, bool))
                break
            self.restore(s0)
            rep = self.solve(poses[n])
            if not rep.ok:
                fail = (int(n), rep.legs_ok, rep.jump)
                break
            q[n], Tp[0][n], Tp[1][n] = rep.q, *rep.Tp
        self.restore(s0)
        return Ball(self, q, Tp, r["res"], fail)

    def solve_many(self, poses) -> list:
        """Each pose solved from the current state (as restore, solve, for
        each): one batched attempt, a walk only where it would subdivide.
        The state is left as it was."""
        poses = np.asarray(poses, float)
        if poses.ndim != 2 or poses.shape[1] != 6:
            raise ValueError(f"solve_many: want n×6 poses, got shape {poses.shape}")
        s0, (Tp, r) = self.save(), self._attempt(poses, self.qs, self.branches)
        ok, bad = r["ok"].all(-1), self._bad(r).any(-1)
        out = []
        for n, pose in enumerate(poses):
            if not ok[n]:
                self.restore(s0)
                out.append(self._report(False, pose_T(self._last, self.center), r["ok"][n], np.zeros(6, bool)))
            elif not bad[n]:
                self.qs = r["q"][n]
                out.append(self._report(True, (Tp[0][n], Tp[1][n]), np.ones(6, bool), np.zeros(6, bool)))
            else:
                self.restore(s0)
                out.append(self.solve(pose))
        self.restore(s0)
        return out


class Ball(Sequence):
    """The error ball's states solved (Platform.solve_ball): q B×6×6 and Tp
    (R B×3×3, t B×3), or fail (index, legs_ok, jump) of the first that does
    not solve; res B×6×3: each leg's reach residuals at each state from the
    pose's own joints on its branches (space/reach.py residuals', the same
    kernel: the batched attempt's, a walked state's too); as a sequence, a
    Report per state (solve_many's)."""

    def __init__(self, platform, q, Tp, res, fail):
        self._p, self.q, self.Tp, self.res, self.fail = platform, q, Tp, res, fail

    def __len__(self) -> int:
        return len(self.q)

    def __getitem__(self, n):
        if isinstance(n, slice):
            return [self[j] for j in range(*n.indices(len(self)))]
        if self.fail is not None:
            raise ValueError("Ball: a state does not solve")
        return Report(
            self._p, True, (self.Tp[0][n], self.Tp[1][n]), self.q[n].copy(), np.ones(6, bool), np.zeros(6, bool)
        )


@dataclass
class State:
    R: np.ndarray  # slots×3×3
    t: np.ndarray  # slots×3
    leg_q: np.ndarray  # 6×6 rad

    def leg_T(self, leg: int, k: int) -> tuple:
        return self.R[2 + 6 * leg + k], self.t[2 + 6 * leg + k]


class Placement:
    """part id -> slot; states at a solved pose or as the CAD file is."""

    def __init__(self, rig: dict):
        self.rig = rig
        slot = {i: 0 for i in rig["frame"]}
        slot.update({i: 1 for i in rig["platform"]["ids"]})
        for leg, g in enumerate(rig["legs"]):
            for k, b in enumerate(rig["bodies"]):
                slot.update({i: 2 + 6 * leg + k for i in g["bodies"][b]})
        self.drive = []  # (slot, leg, point, dir, gain)
        for leg, g in enumerate(rig["legs"]):
            for grp in (g.get("drive") or {}).get("groups", []):
                s = 2 + 36 + len(self.drive)
                self.drive.append((s, leg, np.array(grp["point"], float), np.array(grp["dir"], float), grp["gain"]))
                slot.update({i: s for i in grp["ids"]})
        self.slot, self.n = slot, 2 + 36 + len(self.drive)
        self._dp = np.array([d[2] for d in self.drive]).reshape(-1, 3)
        self._dw = np.array([d[3] for d in self.drive]).reshape(-1, 3)
        self._gain = np.array([d[4] for d in self.drive], float)
        self._dleg = np.array([d[1] for d in self.drive], int)

    def state(self, plate, leg_T, leg_q) -> State:
        R, t = np.empty((self.n, 3, 3)), np.empty((self.n, 3))
        R[0], t[0] = I3, 0
        R[1], t[1] = plate
        R[2:38], t[2:38] = leg_T[0].reshape(36, 3, 3), leg_T[1].reshape(36, 3)
        if self.drive:
            nbgeom.screws(self._dp, self._dw, self._gain * np.asarray(leg_q, float)[self._dleg, 0], R[38:], t[38:])
        return State(R, t, np.asarray(leg_q, float))

    def pose_state(self, r: Report) -> State:
        """At a pose solved by Platform.solve (r.ok): bodies crank … fork, then the bolted mount."""
        R = np.concatenate([r.bodies[0][:, :5], r.mounts[0][:, None]], 1)
        t = np.concatenate([r.bodies[1][:, :5], r.mounts[1][:, None]], 1)
        return self.state(r.plate, (R, t), r.q)

    def ball_states(self, ball: Ball) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """pose_state at every state of a solved Ball, batched -> (R B×slots×3×3,
        t B×slots×3). The same sums: numpy's stacked matmul and einsum sum each
        3×3 as its 2-D one does (tests/test_space_ball.py holds them to it)."""
        P, q, (Rp, tp) = ball._p, ball.q, ball.Tp
        B = len(q)
        R, t = np.empty((B, self.n, 3, 3)), np.empty((B, self.n, 3))
        R[:, 0], t[:, 0] = I3, 0
        R[:, 1], t[:, 1] = Rp @ P.home[0], mv(Rp, P.home[1]) + tp
        bR, bt = P.legs.forward(q)
        bR[:, :, 5], bt[:, :, 5] = Rp[:, None] @ P.mounts[0][None], mv(Rp[:, None], P.mounts[1][None]) + tp[:, None]
        R[:, 2:38], t[:, 2:38] = bR.reshape(B, 36, 3, 3), bt.reshape(B, 36, 3)
        if self.drive:
            m = len(self.drive)
            Rd, td = np.empty((B * m, 3, 3)), np.empty((B * m, 3))
            nbgeom.screws(
                np.tile(self._dp, (B, 1)), np.tile(self._dw, (B, 1)), (self._gain * q[:, self._dleg, 0]).ravel(), Rd, td
            )
            R[:, 38:], t[:, 38:] = Rd.reshape(B, m, 3, 3), td.reshape(B, m, 3)
        return R, t

    def cad_state(self) -> State:
        return self.state((I3, np.zeros(3)), (np.broadcast_to(I3, (6, 6, 3, 3)), np.zeros((6, 6, 3))), np.zeros((6, 6)))
