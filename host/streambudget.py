"""The streaming setpoint filter's budget (host/setpoint.py): host/plan.py's
budget in joint space at a pose, held on the actual motion. Its
acceleration steps (a new target, the speed cap), where a min-jerk plan's
does not: its room holds the peak of the servo's catch-up (catch_up).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .dynamics import SI, Dynamics, ReachBoundary
from .accel_bound import clamp_room
from .machine import ACC
from .plan import budget


class GravityLimit(ValueError):
    """A pose where gravity alone takes a drive's whole stream room (half its ceiling at W): the stream
    cannot be shaped there. The filter stops short of it (host/setpoint.py), never in a host tick."""

    def __init__(self, pose, legs):
        self.pose, self.legs = [float(x) for x in pose], [int(i) for i in legs]
        super().__init__(f"gravity alone exceeds the acceleration budget of legs {self.legs} at "
                         f"[{', '.join(f'{x:.1f}' for x in self.pose)}]")


@dataclass(frozen=True)
class Local:
    """The budget at one pose: J crank rate per pose rate, A motor acceleration
    per pose acceleration (= per_torque·M·J), the drives' catch-up modes
    (V, y: catch_up) with VA = Vᵀ·A, room per leg (rad/s²: half the ceiling
    at W, less gravity)."""
    J: np.ndarray
    A: np.ndarray
    V: np.ndarray
    y: np.ndarray  # (samples, n)
    VA: np.ndarray
    room: np.ndarray

    def peak(self, a) -> np.ndarray:
        """Each drive's peak |α_cmd| (rad/s²) after a step to pose acceleration
        a: max over t of |H(t)·A·a| = |V·(y(t) ∘ Vᵀ·A·a)|, and the steady |A·a|."""
        return np.maximum(np.abs(self.A @ a), np.abs((self.y * (self.VA @ a)) @ self.V.T).max(axis=0))


def catch_up(servo: dict, Jr, ff: float = 0.0, periods: float = 3,
             samples: int = 600) -> tuple[np.ndarray, np.ndarray]:
    """The servo's catch-up (V, y): H(t) = V·diag(y(t))·Vᵀ, α_cmd(t) = H(t)·α_ss after
    the reference acceleration steps (a stream step: a new target from rest
    or from cruise, the speed cap), α_ss = Jr·a the steady command. The
    legs' loops couple through Jr, the motor-side inertia (in J0, rotor
    included: per_torque·M/N):
        Jr·θ̈ = KV·KP·(r − θ) + KV·FF·ṙ − KV·θ̇,
    which decouples on Jr's eigenvectors V, eigenvalues λ: each mode's θ̈
    answers the step as G(s) = (b1·s + b0)/(s² + 2σ·s + b0), b0 = KV·KP/λ,
    b1 = KV·FF/λ, σ = KV/(2λ),
        y(t) = 1 − e^(−σt)·(cos ωd·t + (σ − b1)/ωd·sin ωd·t),
    so H → I: the lag the loop must open to follow, it opens by
    overshooting (peak 1.25–1.41× the steady command over the workspace). Sampled over `periods` damped periods of the slowest
    mode (a period shrinks a swing ≥ 5× at λ ≤ 3.2). The host's F5 acc = 0
    (host/machine.py ACC) holds the drive's ṙ at 0: FF idles, ff = 0. The
    staircase is the chatter (budgeted apart); a delay common to all legs
    acts before the loop, but the legs' own (−0.09 … +0.90 ms, balance/can.py)
    shift the modes' inputs apart: up to 3.6 % over the room (3 poses × 200
    directions), inside TORQUE_SHARE's skew headroom."""
    lam, V = np.linalg.eigh(np.atleast_2d(np.asarray(Jr, float)))
    b0, b1, sig = servo["kv"] * servo["kp"] / lam, servo["kv"] * ff / lam, servo["kv"] / (2 * lam)
    if not (lam > 0).all() or not (sig * sig < b0).all():
        raise ValueError(f"catch_up: the closed form needs an underdamped loop, λ = {lam.tolist()}")
    wd = np.sqrt(b0 - sig * sig)
    t = np.linspace(0, periods * 2 * np.pi / wd.min(), samples + 1)[1:, None]
    y = 1 - np.exp(-sig * t) * (np.cos(wd * t) + (sig - b1) / wd * np.sin(wd * t))
    return V, y


class StreamBudget:
    """The streaming filter's joint-space budget: constant W (crank rad/s: the
    RPM ceiling, and half the drive ceiling at W for chatter: chatter·W ≤
    ½·min(a_max, p_max/(N·W))) and C, the chatter at W (rad/s²); at(pose)
    per leg the acceleration room: half the drive ceiling at W, less
    gravity, for the peak of the servo's catch-up (Local.peak), not only
    the steady command. The ceiling only falls
    with speed, so the budget at W holds at every slower speed. J and M are
    the pose's own: at x = −25 mm pose 0's read the crank rates 1.28× and
    the inertial torque 1.39× low. `dyn` is the budget's own model (its
    passive joints carry on from the last pose it saw); a pose at the edge
    of reach gives None."""

    def __init__(self, dyn: Dynamics, rate: float):
        B = self.B = budget(dyn, rate)
        self.dyn = dyn
        self.W = min(B.w_max, 0.5 * B.a_max / B.chatter, np.sqrt(0.5 * B.p_max / (B.ratio * B.chatter)))
        self.C = B.chatter * self.W
        self.half = 0.5 * min(B.a_max, B.p_max / (B.ratio * self.W))
        if ACC != 0:
            raise ValueError("stream budget: catch_up models F5 acc = 0 (the drive's FF idle)")
        if self.at(np.zeros(6)) is None:
            raise ValueError("stream budget: pose 0 is out of reach")

    def holds(self, pose, dyn: Dynamics) -> bool:
        """Gravity leaves every drive room at pose (at's own test), on `dyn`: a model of the caller's own, so
        this one's passive joints keep their branch (a pose at the edge of reach: True, at holds the last)."""
        try:
            g = dyn.model(pose)["g"]
        except ReachBoundary:
            return True
        return bool((self.half - self.B.per_torque * np.abs(g) > 0).all())

    def at(self, pose) -> Local | None:
        try:
            m = self.dyn.model(pose)
        except ReachBoundary:
            return None
        J = m["Jq"] * SI
        room = self.half - self.B.per_torque * np.abs(m["g"])
        if not (room > 0).all():
            raise GravityLimit(pose, np.flatnonzero(room <= 0))
        room = clamp_room(room, self.dyn.drive["ratio"])  # X68: never more than the transmission's observed-failure bound (host/accel_bound.py)
        A = self.B.per_torque * m["M"] @ J
        V, y = catch_up(self.dyn.servo, self.B.per_torque * m["M"] / self.B.ratio)
        return Local(J, A, V, y, V.T @ A, room)
