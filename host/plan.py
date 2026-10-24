"""Host motion planning from the platform's dynamics (host/dynamics.py) and
the fitted servo (servo.json).

plan_move: point-to-point move as a straight line in pose space timed by the
minimum-jerk profile u(τ) = 10τ³ − 15τ⁴ + 6τ⁵ (the smoothest rest-to-rest
profile: zero velocity and acceleration at both ends, minimal ∫jerk²).
Its duration is the shortest T keeping every motor, sampled along the path,
within
  speed:  ω = N·|q̇| ≤ rpm_max                                (∝ 1/T)
  torque: |M q̈ + h + g|/(η·N·J0) + chatter(ω) ≤ TORQUE_SHARE·min(A_MAX, P_ACC/ω)
in motor acceleration units (balance/servo.py ceiling: the voltage limit P/ω
at speed, the accelerating P everywhere; at the machine's 24 V the dq motor's
ceiling, held as its constant-power envelope: _power), where M q̈ + h ∝ 1/T², g is fixed
and chatter(ω) = KV·KP·ω·(1/rate + spread)/2: with F5 acc = 0 the servo
reference steps by ω/rate every host tick, and the shaft, following at the
loop's bandwidth, sits mid-band; α_cmd = KV·(KP·(r − θ) − θ̇) answers the
reference's distance from it. Evenly applied steps make a band of ω/rate;
on the machine the band runs `spread` wider (delivery_spread: measured on
the model, host/delivery.py): each drive's reference steps on its own tick
(the G474 locked to it, host/fwsend.py), held one tick or, at the
pattern's gap, two about the trajectory (docs/hardware/g474-delivery.md).
Bounding |g + c/T²| by |g| + |c|/T² makes the torque bound a quadratic in
1/T (closed form) and the voltage bound, times ω ∝ 1/T, a cubic
(bisection); gravity is ~5 % of the ceiling, so the bound costs little.
One knob: speed s ∈ (0, 1] -> T = T_min / s.

The same budget in joint space at a pose, for the streaming setpoint
filter: host/streambudget.py.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np

from balance.servo import RPM

from .dynamics import Dynamics, ReachBoundary
from .delivery import check_rate, spread
from .machine import ACC, RPM_MAX  # noqa: F401 (RPM_MAX re-exported:) the default cap (the host's parameter: Dynamics.rpm_max)

# Share of the fitted acceleration ceiling a plan may use; the rest is the
# servo's feedback headroom (delays, leg-to-leg skew, model error).
TORQUE_SHARE = 0.8
CHATTER_ENV = "SP2_CHATTER"  # a what-if: the chatter term × this (default 1; docs/mechanics.md §4, the ratio lever)
SAMPLES = 61  # along τ ∈ [0, 1]
DU = 1e-3  # path-parameter step for dq/du, d²q/du²


def min_jerk(tau: float) -> tuple[float, float, float]:
    """(u, du/dτ, d²u/dτ²)."""
    t = min(max(tau, 0.0), 1.0)
    return t ** 3 * (10 - 15 * t + 6 * t * t), 30 * t * t * (1 - t) ** 2, 60 * t * (1 - t) * (1 - 2 * t)


@dataclass(frozen=True)
class Budget:
    """The motor-side budget of one drive (identical for every leg)."""
    per_torque: float  # motor rad/s² per crank N·m
    chatter: float  # motor rad/s² per crank rad/s
    a_max: float  # rad/s², the acceleration share
    p_max: float  # rad²/s³, its voltage-limited share (ceiling p_max/ω at motor speed ω)
    ratio: float
    w_max: float  # crank rad/s, the speed ceiling

    def share(self, a: float, w: float) -> float:
        """Share of the drive ceiling used by acceleration need a (rad/s²) at crank speed w."""
        return a / min(self.a_max, self.p_max / max(self.ratio * w, 1e-9))


def delivery_spread(rate: float) -> float:
    """s: how much wider than one host step the band of the drives' reference
    runs on the machine's timing (USB, the G474's delivery locked to each
    drive's tick, the CAN buses), measured on the model (host/delivery.py ->
    web/assets/delivery.json; refused if missing or stale); USB's rare
    hiccups are not in it: a drive saturates for a tick or two then."""
    check_rate(rate)
    return spread()


def chatter_scale() -> float:
    """SP2_CHATTER's scale of the chatter term (1 as built): an attribution what-if, the budget's F5-step band
    narrowed with the drive, the plant and everything else as they are."""
    v = os.environ.get(CHATTER_ENV, "").strip()
    x = float(v) if v else 1.0
    if not x > 0:
        raise ValueError(f"{CHATTER_ENV}={v}: want > 0")
    return x


def budget(dyn: Dynamics, rate: float) -> Budget:
    if not rate > 0:
        raise ValueError(f"the budget needs the host rate, got {rate}")
    N, eta, j0, servo = dyn.drive["ratio"], dyn.drive["efficiency"], dyn.j0, dyn.servo
    chatter = servo["kv"] * servo["kp"] * N * (1 / rate + delivery_spread(rate)) / 2 * chatter_scale()
    return Budget(per_torque=1 / (eta * N * j0), chatter=chatter,
                  a_max=TORQUE_SHARE * servo["amax"], p_max=TORQUE_SHARE * _power(servo, dyn.rpm_max * RPM),
                  ratio=N, w_max=dyn.rpm_max * RPM / N)


def _power(servo: dict, w_max: float) -> float:
    """rad²/s³: the drive's voltage-limited ceiling as P/ω, at the machine's
    supply (balance/servo.py with_vdc: the dq motor): the largest P with P/ω
    under the dq ceiling from where it leaves A_MAX up to w_max (motor rad/s);
    below there A_MAX binds anyway. A servo without the dq tables (the bench P)
    is refused: Dynamics always has them, and the bench supply is not the machine."""
    if "dq" not in servo:
        raise ValueError("_power: the servo has no dq ceiling (balance/servo.py with_vdc)")
    dw, acc, _ = servo["dq"]
    alpha = np.array(acc)
    w = dw * np.arange(len(alpha))
    m = (w > 0) & (w <= w_max * (1 + 1e-9)) & (alpha < servo["amax"] * (1 - 1e-12))
    return float(np.min(alpha[m] * w[m])) if m.any() else servo["amax"] * w_max


def _root2(a: float, b: float, c: float) -> float:
    """Largest x ≥ 0 with a·x² + b·x ≤ c (a, b ≥ 0, c > 0)."""
    if a > 0:
        return (-b + np.sqrt(b * b + 4 * a * c)) / (2 * a)
    return c / b if b > 0 else np.inf


def _root3(a: float, b: float, c: float, k: float, p: float) -> float:
    """Largest x ≥ 0 with (a·x² + b·x + c)·k·x ≤ p (all ≥ 0; the left side rises with x)."""
    if not k > 0 or a + b + c == 0:
        return np.inf
    f = lambda x: (a * x * x + b * x + c) * k * x - p  # noqa: E731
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


def plan_move(dyn: Dynamics, rate: float, start, end, speed: float = 1.0) -> Plan:
    """Minimum-jerk move start -> end (poses, mm, deg) at `speed` of the
    fastest the drives allow. Raises if the straight path leaves the workspace."""
    if not 0 < speed <= 1:
        raise ValueError(f"speed {speed}: need 0 < speed <= 1")
    a, b = np.asarray(start, float), np.asarray(end, float)
    d = b - a
    if np.abs(d).max() < 1e-9:
        return Plan(a, b, 0.0, 0.0, None)
    B = budget(dyn, rate)
    dyn.place(a)
    Tmin, binding = 0.0, None
    for j in range(SAMPLES):
        tau = j / (SAMPLES - 1)
        u, s1, s2 = min_jerk(tau)
        if s1 == 0 and s2 == 0:
            continue  # the ends: at rest, gravity only (always within budget)
        qm, q0, qp = (dyn.crank_q(a + uu * d) for uu in (u - DU, u, u + DU))
        if qm is None or q0 is None or qp is None:
            raise ValueError(f"the straight path leaves the workspace near u = {u:.3f}")
        qu, quu = (qp - qm) / (2 * DU), (qp - 2 * q0 + qm) / DU ** 2
        qd1 = qu * s1  # at T = 1: q̇₁ = q_u·s1, q̈₁ = q_uu·s1² + q_u·s2; h is quadratic in q̇
        try:
            m = dyn.model(a + u * d, qd1)
        except ReachBoundary as e:
            raise ValueError(f"the straight path leaves the workspace near u = {u:.3f}") from e
        Mq = m["M"] @ (quu * s1 * s1 + qu * s2)
        for i in range(len(qu)):
            T = abs(qd1[i]) / B.w_max
            if T > Tmin:
                Tmin, binding = T, {"kind": "speed", "leg": i, "tau": tau}
            room = B.a_max - B.per_torque * abs(m["g"][i])
            if not room > 0:
                raise ValueError(f"gravity alone exceeds the torque share on leg {i}")
            # |c|·x² + chatter·|q̇₁|·x ≤ room, and (that + gravity)·N·|q̇₁|·x ≤ p_max; x = 1/T
            c, bb = B.per_torque * abs(Mq[i] + m["h"][i]), B.chatter * abs(qd1[i])
            x = min(_root2(c, bb, room),
                    _root3(c, bb, B.per_torque * abs(m["g"][i]), B.ratio * abs(qd1[i]), B.p_max))
            if 1 / x > Tmin:
                Tmin, binding = 1 / x, {"kind": "torque", "leg": i, "tau": tau}
    return Plan(a, b, Tmin / speed, Tmin, binding)


class Path:
    """Plans through waypoints, one after another, at rest at each (a way out from a rest
    outside the motion space: host/safety.py, host/escape.py): a Plan's interface."""

    def __init__(self, plans: list[Plan]):
        self.plans = plans
        self.start, self.end = plans[0].start, plans[-1].end
        self.T, self.Tmin = sum(p.T for p in plans), sum(p.Tmin for p in plans)
        self.binding = max(plans, key=lambda p: p.Tmin).binding

    def _at(self, t: float) -> tuple[Plan, float]:
        for p in self.plans[:-1]:
            if t < p.T:
                return p, t
            t -= p.T
        return self.plans[-1], t

    def __call__(self, t: float) -> np.ndarray:
        p, s = self._at(t)
        return p(min(s, p.T))

    def rate(self, t: float) -> np.ndarray:
        p, s = self._at(t)
        return p.rate(s)


def plan_path(dyn: Dynamics, rate: float, points, speed: float = 1.0) -> Plan | Path:
    """Minimum-jerk moves through `points` (the certified waypoints, start first), at rest at each."""
    plans = [plan_move(dyn, rate, a, b, speed) for a, b in zip(points[:-1], points[1:])]
    return plans[0] if len(plans) == 1 else Path(plans)
