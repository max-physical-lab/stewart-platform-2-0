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

StreamBudget: the same budget in joint space at a pose, for the streaming
setpoint filter (host/setpoint.py) to hold on the actual motion. Its
acceleration steps (a new target, the speed cap), where a min-jerk plan's
does not: its room holds the peak of the servo's catch-up (catch_up).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from balance.servo import RPM

from .dynamics import SI, Dynamics, ReachBoundary
from .delivery import check_rate, spread
from .machine import ACC, RPM_MAX  # noqa: F401 (RPM_MAX re-exported:) the default cap (the host's parameter: Dynamics.rpm_max)

# Share of the fitted acceleration ceiling a plan may use; the rest is the
# servo's feedback headroom (delays, leg-to-leg skew, model error).
TORQUE_SHARE = 0.8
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
        qs = [dyn.crank_q(a + uu * d) for uu in (u - DU, u, u + DU)]
        if any(q is None for q in qs):
            raise ValueError(f"the straight path leaves the workspace near u = {u:.3f}")
        qm, q0, qp = qs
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

    def at(self, pose) -> Local | None:
        try:
            m = self.dyn.model(pose)
        except ReachBoundary:
            return None
        J = m["Jq"] * SI
        room = self.half - self.B.per_torque * np.abs(m["g"])
        if not (room > 0).all():
            raise ValueError(f"gravity alone exceeds the acceleration budget at {list(pose)}")
        A = self.B.per_torque * m["M"] @ J
        V, y = catch_up(self.dyn.servo, self.B.per_torque * m["M"] / self.B.ratio)
        return Local(J, A, V, y, V.T @ A, room)
