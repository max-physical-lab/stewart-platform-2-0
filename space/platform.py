"""The platform with its IK branch (web/kin/platform.js) and where every part
is at a solved pose (web/kin/placement.js).

Platform.solve(pose) walks from the last solved pose: a step that would turn
any joint more than MAX_JOINT_STEP, or pass a crank close to its branch
point (`flip`), is halved (MAX_DEPTH times, then those legs fail: `jump`).
Transactional: a failed solve leaves the tracked state as it was.

A placement State holds one transform per slot — 0 the frame, 1 the plate,
2 + 6·leg + k the leg's chain body k (crank … mount), then each gearbox
pulley group — and Placement maps every part id to its slot.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import ik, nbgeom
from .kin import MAX_DEPTH, MAX_JOINT_STEP, ZERO, Legs, compose, pose_T, wrap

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
        self.legs = Legs(rig)
        self.joints = [[j["name"] for j in g["joints"]] for g in rig["legs"]]  # A Rc R1 Rr R2 R3, each leg
        self.center = np.array(rig["platform"]["center"], float)
        self.home = _T(rig["platform"]["home"])
        M = [_T(g["mount"]) for g in rig["legs"]]
        self.mounts = np.ascontiguousarray([m[0] for m in M]), np.ascontiguousarray([m[1] for m in M])
        first = self._attempt(ZERO, np.zeros((6, 6)), None)
        if not first[1]["ok"].all():
            raise RuntimeError("pose zero does not close every leg")
        self.home_q, self.branches = first[1]["q"].copy(), first[1]["branch"].copy()
        self.reset()

    def _attempt(self, pose, prev, branches):
        pose = np.asarray(pose, float)
        flat = np.ascontiguousarray(pose.reshape(-1, 6))
        B = len(flat)
        Rp, tp, Rt, tt = np.empty((B, 3, 3)), np.empty((B, 3)), np.empty((B, 6, 3, 3)), np.empty((B, 6, 3))
        ik.targets(flat, self.center, *self.mounts, Rp, tp, Rt, tt)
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

    def _walk(self, pose, depth):
        """None on success (the state at pose), else (legs ok, jump)."""
        _, r = self._attempt(pose, self.qs, self.branches)
        if not r["ok"].all():
            return r["ok"], np.zeros(6, bool)
        bad = self._bad(r)
        if bad.any():
            if depth >= MAX_DEPTH:  # likely a branch flip: fail the legs that jumped
                return ~bad, bad
            fail = self._walk((np.asarray(pose) + self._last) / 2, depth + 1)
            return fail if fail is not None else self._walk(pose, depth + 1)
        self.qs, self._last = r["q"], np.array(pose, float)
        return None

    def solve(self, pose) -> Report:
        pose = np.asarray(pose, float)
        kept = self.save()
        fail = self._walk(pose, 0)
        if fail is None:
            return self._report(True, pose_T(pose, self.center), np.ones(6, bool), np.zeros(6, bool))
        self.restore(kept)
        return self._report(False, pose_T(self._last, self.center), *fail)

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

    def batch(self, reports) -> tuple:
        """Every slot's transform at each of the solved reports at once (pose_state's,
        stacked) -> (R n×slots×3×3, t n×slots×3)."""
        p = reports[0]._p
        n, q = len(reports), np.stack([r.q for r in reports])
        Tp = np.stack([r.Tp[0] for r in reports]), np.stack([r.Tp[1] for r in reports])
        R, t = np.empty((n, self.n, 3, 3)), np.empty((n, self.n, 3))
        R[:, 0], t[:, 0] = I3, 0
        R[:, 1], t[:, 1] = compose(Tp, p.home)
        B = p.legs.forward(q)
        R[:, 2:38].reshape(n, 6, 6, 3, 3)[:, :, :5] = B[0][:, :, :5]
        t[:, 2:38].reshape(n, 6, 6, 3)[:, :, :5] = B[1][:, :, :5]
        M = compose((Tp[0][:, None], Tp[1][:, None]), p.mounts)
        R[:, 2:38].reshape(n, 6, 6, 3, 3)[:, :, 5], t[:, 2:38].reshape(n, 6, 6, 3)[:, :, 5] = M
        if self.drive:
            m = len(self.drive)
            DR, Dt = np.empty((n * m, 3, 3)), np.empty((n * m, 3))
            nbgeom.screws(np.tile(self._dp, (n, 1)), np.tile(self._dw, (n, 1)),
                          (self._gain * q[:, self._dleg, 0]).ravel(), DR, Dt)
            R[:, 38:], t[:, 38:] = DR.reshape(n, m, 3, 3), Dt.reshape(n, m, 3)
        return R, t

    def cad_state(self) -> State:
        return self.state((I3, np.zeros(3)), (np.broadcast_to(I3, (6, 6, 3, 3)), np.zeros((6, 6, 3))),
                          np.zeros((6, 6)))
