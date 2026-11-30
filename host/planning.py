"""The one move planner (P1.14b2): plan_move, a minimum-jerk move timed by the rig's budget. Pure: the real path imports it (the crank-level
rig's move, host/cranklevel/rigengine.py), so nothing here loads the simulator; the platform's rig (host/dynamics.py Dynamics: the fitted drives) is the
one rig that does, and plan.py keeps the platform's budget and delivery terms.

A rig is a PlanRig (place, crank_q, model, budget): plan_move times the straight line from start to end in its pose space so that every
leg's crank rate stays within the budget's speed W and its acceleration within the room (the torque and power shares of the drive; on the
crank rig, the CrankBudget ceilings) and within the crank's own acceleration cap (`a_crank`: the transmission's X68 cap, host/safety/accel.py;
a plan past it would only be refused by the certification or stopped by the runtime guard, so the planner times the move to it: binding
`accel`). The cap holds the continuous peak of each leg's q̈ (the τ samples' largest, refined between its neighbours: _peak_qdd1), so the
tick's second difference, a triangle-weighted mean of q̈ over two ticks, never reads past it (host/safety/accel.py). The move's duration is the shortest T that holds, scaled by the speed share: T = Tmin / speed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from core.profile import min_jerk

SAMPLES = 61  # along τ ∈ [0, 1]
DU = 1e-3  # path-parameter step for dq/du, d²q/du²
TAU_TOL = 1e-6  # the refined peak's τ, as a share of the move (0.2 µs on a 0.2 s move): numerical precision, not a margin


@dataclass(frozen=True)
class Budget:
    """The motor-side budget of one drive (identical for every leg): the platform's drives, or the crank rig's crank (host/cranklevel/rigmap.py)."""
    per_torque: float  # motor rad/s² per crank N·m
    chatter: float  # motor rad/s² per crank rad/s
    a_max: float  # rad/s², the acceleration share
    p_max: float  # rad²/s³, its voltage-limited share (ceiling p_max/ω at motor speed ω); inf: no power ceiling
    ratio: float
    w_max: float  # crank rad/s, the speed ceiling
    a_crank: float = float("inf")  # crank rad/s², the acceleration cap of the transmission (X68); inf: none beyond a_max

    def share(self, a: float, w: float) -> float:
        """Share of the drive ceiling used by acceleration need a (rad/s²) at crank speed w."""
        return a / min(self.a_max, self.p_max / max(self.ratio * w, 1e-9))


class ReachBoundary(ValueError):
    """The pose, or a finite-difference neighbor, has a leg that cannot close."""


class PlanRig(Protocol):
    """What the one planner needs of a rig (P1.14b2): the pose's crank angles and torque model, and the rig's budget. The platform's rig is
    host/dynamics.py Dynamics (the fitted drives); the crank-level rig's is host/cranklevel/rigmap.py CrankRig (the identity map, one inertia, the
    CrankBudget ceilings)."""

    def place(self, pose) -> object: ...

    def crank_q(self, pose) -> np.ndarray | None: ...

    def model(self, pose, qd=None) -> dict: ...

    def budget(self, rate: float) -> "Budget": ...


def _root2(a: float, b: float, c: float) -> float:
    """Largest x ≥ 0 with a·x² + b·x ≤ c (a, b ≥ 0, c > 0)."""
    if a > 0:
        return (-b + np.sqrt(b * b + 4 * a * c)) / (2 * a)
    return c / b if b > 0 else np.inf


def _root3(a: float, b: float, c: float, k: float, p: float) -> float:
    """Largest x ≥ 0 with (a·x² + b·x + c)·k·x ≤ p (all ≥ 0; the left side rises with x)."""
    if not k > 0 or a + b + c == 0:
        return np.inf
    f = lambda x: (a * x * x + b * x + c) * k * x - p
    lo, hi = 0.0, 1.0
    while f(hi) < 0:
        hi *= 2
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
    return lo


@dataclass(frozen=True)
class Plan:
    start: np.ndarray
    end: np.ndarray
    T: float  # s
    Tmin: float  # s, at full speed
    binding: dict | None  # {kind: speed|torque, leg, tau} that sets Tmin

    def __call__(self, t: float) -> np.ndarray:
        """The pose at t s into the move."""
        if self.T <= 0:
            return self.end.copy()
        return self.start + min_jerk(t / self.T)[0] * (self.end - self.start)

    def rate(self, t: float) -> np.ndarray:
        """Pose units/s at t."""
        if self.T <= 0 or not 0 <= t <= self.T:
            return np.zeros(6)
        return min_jerk(t / self.T)[1] / self.T * (self.end - self.start)


def plan_move(rig: PlanRig, rate: float, start, end, speed: float = 1.0) -> Plan:
    """Minimum-jerk move start -> end (poses; mm, deg on the platform, rad on the crank rig) at `speed` of the fastest the rig's budget
    allows (the one planner of both rigs, P1.14b2). Raises if the straight path leaves the workspace."""
    if not 0 < speed <= 1:
        raise ValueError(f"speed {speed}: need 0 < speed <= 1")
    a, b = np.asarray(start, float), np.asarray(end, float)
    d = b - a
    if np.abs(d).max() < 1e-9:
        return Plan(a, b, 0.0, 0.0, None)
    B = rig.budget(rate)
    rig.place(a)
    Tmin, binding = 0.0, None
    peak = np.zeros(0)  # per leg: (largest sampled |q̈₁|, its sample j)
    at = np.zeros(0, int)
    for j in range(SAMPLES):
        tau = j / (SAMPLES - 1)
        u, s1, s2 = min_jerk(tau)
        if s1 == 0 and s2 == 0:
            continue  # the ends: at rest, gravity only (always within budget)
        qm, q0, qp = (rig.crank_q(a + uu * d) for uu in (u - DU, u, u + DU))
        if qm is None or q0 is None or qp is None:
            raise ValueError(f"the straight path leaves the workspace near u = {u:.3f}")
        qu, quu = (qp - qm) / (2 * DU), (qp - 2 * q0 + qm) / DU ** 2
        qd1 = qu * s1  # at T = 1: q̇₁ = q_u·s1, q̈₁ = q_uu·s1² + q_u·s2; h is quadratic in q̇
        try:
            m = rig.model(a + u * d, qd1)
        except ReachBoundary as e:
            raise ValueError(f"the straight path leaves the workspace near u = {u:.3f}") from e
        qdd1 = quu * s1 * s1 + qu * s2  # at T = 1: q̈ scales as 1/T²
        if not len(peak):
            peak, at = np.zeros(len(qdd1)), np.zeros(len(qdd1), int)
        more = np.abs(qdd1) > peak
        peak, at = np.where(more, np.abs(qdd1), peak), np.where(more, j, at)
        Mq = m["M"] @ qdd1
        for i in range(len(qu)):
            T = abs(qd1[i]) / B.w_max
            if T > Tmin:
                Tmin, binding = T, {"kind": "speed", "leg": i, "tau": tau}
            room = B.a_max - B.per_torque * abs(m["g"][i])
            if not room > 0:
                raise ValueError(f"gravity alone exceeds the torque share on leg {i}")
            # |c|·x² + chatter·|q̇₁|·x ≤ room, and (that + gravity)·N·|q̇₁|·x ≤ p_max; x = 1/T
            c, bb = B.per_torque * abs(Mq[i] + m["h"][i]), B.chatter * abs(qd1[i])
            x = min(_root2(c, bb, room),  # (a rig with no power ceiling: p_max inf, the cube root is not bound)
                    _root3(c, bb, B.per_torque * abs(m["g"][i]), B.ratio * abs(qd1[i]), B.p_max) if np.isfinite(B.p_max) else np.inf)
            if 1 / x > Tmin:
                Tmin, binding = 1 / x, {"kind": "torque", "leg": i, "tau": tau}
    if np.isfinite(B.a_crank):
        for i in range(len(peak)):
            tau, q = _peak_qdd1(rig, a, d, i, int(at[i]))
            T = float(np.sqrt(q / B.a_crank))
            if T > Tmin:
                Tmin, binding = T, {"kind": "accel", "leg": i, "tau": tau}
    return Plan(a, b, Tmin / speed, Tmin, binding)


def _qdd1(rig: PlanRig, a, d, i: int, tau: float) -> float:
    """|q̈₁| of leg i at τ (T = 1): q_uu·s1² + q_u·s2 (as plan_move's samples)."""
    u, s1, s2 = min_jerk(tau)
    qm, q0, qp = (rig.crank_q(a + uu * d) for uu in (u - DU, u, u + DU))
    if qm is None or q0 is None or qp is None:
        raise ValueError(f"the straight path leaves the workspace near u = {u:.3f}")
    return float(abs((qp[i] - 2 * q0[i] + qm[i]) / DU ** 2 * s1 * s1 + (qp[i] - qm[i]) / (2 * DU) * s2))


def _peak_qdd1(rig: PlanRig, a, d, i: int, j: int) -> tuple[float, float]:
    """(τ, |q̈₁|) of leg i's largest |q̈₁|: golden-section search between the neighbours of sample j, the samples' largest (q̈ is smooth:
    one peak there), to TAU_TOL; never under the sample itself."""
    lo, hi = max(j - 1, 0) / (SAMPLES - 1), min(j + 1, SAMPLES - 1) / (SAMPLES - 1)
    g = (np.sqrt(5) - 1) / 2
    x1, x2 = hi - g * (hi - lo), lo + g * (hi - lo)
    f1, f2 = _qdd1(rig, a, d, i, x1), _qdd1(rig, a, d, i, x2)
    while hi - lo > TAU_TOL:
        if f1 >= f2:
            hi, x2, f2 = x2, x1, f1
            x1 = hi - g * (hi - lo)
            f1 = _qdd1(rig, a, d, i, x1)
        else:
            lo, x1, f1 = x1, x2, f2
            x2 = lo + g * (hi - lo)
            f2 = _qdd1(rig, a, d, i, x2)
    best = max((f1, x1), (f2, x2), (_qdd1(rig, a, d, i, j / (SAMPLES - 1)), j / (SAMPLES - 1)))
    return best[1], best[0]


