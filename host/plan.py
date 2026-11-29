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

import numpy as np

from balance.servo import RPM

from .planning import Budget, Plan, PlanRig, plan_move  # (the one planner: host/planning.py, pure; re-exported here for the platform's callers)
from .dynamics import Dynamics
from .delivery import check_rate, spread
from .machine import ACC, RPM_MAX  # noqa: F401 (RPM_MAX re-exported:) the default cap (the host's parameter: Dynamics.rpm_max)
from .minjerk import min_jerk  # noqa: F401 (the one definition: host/minjerk.py, the pure home the real path may import; X69)

# Share of the fitted acceleration ceiling a plan may use; the rest is the
# servo's feedback headroom (delays, leg-to-leg skew, model error).
TORQUE_SHARE = 0.8


def min_jerk(tau: float) -> tuple[float, float, float]:
    """(u, du/dτ, d²u/dτ²)."""
    t = min(max(tau, 0.0), 1.0)
    return t ** 3 * (10 - 15 * t + 6 * t * t), 30 * t * t * (1 - t) ** 2, 60 * t * (1 - t) * (1 - 2 * t)


def delivery_spread(rate: float) -> float:
    """s: how much wider than one host step the band of the drives' reference
    runs on the machine's timing (USB, the G474's delivery locked to each
    drive's tick, the CAN buses), measured on the model (host/delivery.py ->
    web/assets/delivery.json; refused if missing or stale); USB's rare
    hiccups are not in it: a drive saturates for a tick or two then."""
    check_rate(rate)
    return spread()


def budget(dyn: Dynamics, rate: float) -> Budget:
    if not rate > 0:
        raise ValueError(f"the budget needs the host rate, got {rate}")
    N, eta, j0, servo = dyn.drive["ratio"], dyn.drive["efficiency"], dyn.j0, dyn.servo
    chatter = servo["kv"] * servo["kp"] * N * (1 / rate + delivery_spread(rate)) / 2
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


def plan_path(rig: PlanRig, rate: float, points, speed: float = 1.0) -> Plan | Path:
    """Minimum-jerk moves through `points` (the certified waypoints, start first), at rest at each."""
    plans = [plan_move(rig, rate, a, b, speed) for a, b in zip(points[:-1], points[1:])]
    return plans[0] if len(plans) == 1 else Path(plans)
