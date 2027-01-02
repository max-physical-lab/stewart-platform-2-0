"""The streaming setpoint filter's budget (host/rules/setpoint.py): host/rules/plan.py's
budget in joint space at a pose, held on the actual motion. Its
acceleration steps (a new target, the speed cap), where a min-jerk plan's
does not: its room holds the peak of the servo's catch-up (catch_up).
"""

from __future__ import annotations

import numpy as np

from host.rules.dynamics import SI, Dynamics, ReachBoundary, model_for
from host.rules.streamparts import CrankBudget, GravityLimit, Local  # noqa: F401 (the stream filter's parts: streamparts.py, re-exported)
from host.machine.machine import ACC
from host.rules.plan import budget
from host.safety.accel import CrankCap


def catch_up(servo: dict, Jr, ff: float = 0.0, periods: float = 3, samples: int = 600) -> tuple[np.ndarray, np.ndarray]:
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
    overshooting (peak 1.38–1.67× the steady command at home and the motion space's extreme poses: tests/test_catch_up.py). Sampled over `periods` damped periods of the slowest
    mode (a period shrinks a swing ≥ 5× at λ ≤ 3.2). The host's F5 acc = 0
    (host/machine/machine.py ACC) holds the drive's ṙ at 0: FF idles, ff = 0. The
    staircase is the chatter (budgeted apart); a delay common to all legs
    acts before the loop, but the legs' own (−0.09 … +0.90 ms, hwc/motor/emu/can.py)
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
        # 0.5 is the share held back for chatter: chosen, not measured (the chatter torque actually taken is unmeasured).
        self.W = min(B.w_max, 0.5 * B.a_max / B.chatter, np.sqrt(0.5 * B.p_max / (B.ratio * B.chatter)))
        self.C = B.chatter * self.W
        self.a_crank = (
            B.a_crank
        )  # the transmission's cap: the stream's crank acceleration too, not only the drives' room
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
        A = self.B.per_torque * m["M"] @ J
        V, y = catch_up(self.dyn.servo, self.B.per_torque * m["M"] / self.B.ratio)
        return Local(J, A, V, y, V.T @ A, room)


def stream_filter(rig: dict, rate: float, start=None):
    """The platform's one stream filter (host/rules/setpoint.py): StreamBudget at the setpoint's own pose (a dynamics model each REFRESH, as the
    simulation's), and the refused stream's own model for `holds`, built when first asked. The simulation's Motion and the real machine's
    Stream both take it from here (the earlier 6-D table held unreachable corners in every cell). Its
    steps are held to the crank's cap as the runtime guard reads it, on the platform's IK (host/safety/accel.py)."""
    from kin.crank import CrankIK  # lazy: defers numba

    from host.rules.setpoint import StreamFilter  # lazy: defers numba

    budget, check = StreamBudget(model_for(rig), rate), []

    def holds(pose) -> bool:
        if not check:
            check.append(model_for(rig))
        return budget.holds(pose, check[0])

    return StreamFilter(budget, start, holds=holds, crank=CrankCap(CrankIK(rig).reach, budget.a_crank, rate))
