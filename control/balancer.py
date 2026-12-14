"""The balancer: where to tilt the plate, from the estimate of the ball, as a command the drives can follow by construction.

Units: mm, s, deg (poses). A tilt is held as the ball's plate-frame acceleration a it gives (mm/s², 2-vector;
a = g/(1+k)·(sin pitch, −sin roll·cos pitch), control/ctlkernel.py tilt_pose), so the tilt cap is a disk |a| ≤ a_cap.

**The command shaper.** The law does not stream the tilt it wants (u) but a state that follows it:

    x1 ← x1 + ω·h·(u − x1)     (this step no longer than r·min(h, h of the tick before))
    a  ← a  + ω·h·(x1 − a)     → the plate

h = min(dt, 1/ω), r the tilt-rate bound in a-units. ω·h ≤ 1, so each step is a convex combination, and with |u| ≤ a_cap:

- |x1|, |a| ≤ a_cap: the cap is never crossed, with no clamp and no braking rule;
- |ȧ| ≤ r;
- the change of ȧ between two ticks, read as the runtime guard reads it (Δv over (dt + dt_prev)/2,
  host/safety/accel.py), is ≤ 2·ω·r on regular ticks and ≤ 4·ω·r around a stall longer than 1/ω.

So whatever the estimate does (camera noise, a jump, a ball lost and found, a target moved) the plate's acceleration stays
bounded. `bound` lowers ω until 4·ω·r is within the crank's bound (control/feasible.py). The ball stays on the plate where
s·θ̈ < g: 2·ω·r = 35 rad/s² at the default is half of g at the plate's edge (140 mm).

**The law.** Per axis, with e = p − target, v, and δ1 = x1 + b, δ2 = a + b (b: the acceleration the model misses, the
filter's bias, control/estimator.py):

    ė = v,   v̇ = δ2,   δ̇2 = ω(δ1 − δ2),   δ̇1 = ω(u + b − δ1)

u = −b − K·[e, v, δ1, δ2]: LQR (continuous Riccati) with Bryson weights, the shaper part of the plant the gain is designed
for, so its lag is not a surprise to it. b is also the integral action: a ball held off the target by friction or a level
error reads as a missing acceleration, and the tilt keeps moving until the ball arrives. So does a ball that static
friction holds a few mm off: the tilt winds up until it breaks loose and goes past, every few seconds (REAL and SIM,
2026-12-14); a ball slow under a leaning plate is held so, and `rest` leaves it where it is (at_rest). Without an estimate
(no ball yet, or a lost one forgotten) u = 0: the plate goes level at up to `level` deg/s.

**Following a path** (set_reference, control/reference.py): e = p − r(τ) and the velocity relative to ṙ. The feedforward is
the path's acceleration r̈ taken ahead by what each stage lags: a follows r̈(τ + lag), x1 r̈(τ + lag + 1/ω), u
r̈(τ + lag + 2/ω) (lag: the drives', s), so on the path δ1 = δ2 = 0 and the feedback has nothing to correct.

**Where the plate turns.** A ball rolling on a plate that pitches by θ about a point h below its top obeys (Lagrange, per
axis; s along the plate, r the ball's radius) (1+k)·s̈ = (h + (1+k)·r)·θ̈ + s·θ̇² − g·sin θ. So every tilt turns about the
point h = −(1+k)·r, i.e. (1+k)·r above the top (`pivot`, plate frame): the θ̈ term vanishes and the filter's input model
(gravity alone) holds, exactly so per axis (both tilted, Ry·Rx also twists the plate about its normal: second order). The
pivot costs a translation (I − R)·c: ~15 mm at 12°.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.linalg import solve_continuous_are

from control.ctlkernel import tilt_pose
from control.feasible import crank_limits
from control.reference import check
from core.angle import DEG
from core.units import G_MM


@dataclass(frozen=True)
class ControlSpec:
    e: float = 4.0  # mm } Bryson weights: errors of equal cost
    v: float = 100.0  # mm/s
    u: float = 100.0  # mm/s² of tilt (≈ 0.9° for a solid ball)
    omega: float = 15.0  # rad/s, the shaper's corner (two stages: ~2/ω of lag)
    slew: float = 66.0  # deg/s, the tilt's rate bound; 2·ω·slew = 35 rad/s², half of g at the plate's edge
    level: float = 10.0  # deg/s, the rate back to level without an estimate
    tilt_max: float = 12.0  # deg, the tilt cap
    target: tuple[float, float] = (0.0, 0.0)  # mm, where the ball should rest
    rest: float = 8.0  # mm: a ball this close to its target that is slow under a leaning plate is left where it is (at_rest; 0: off)
    rest_v: float = 30.0  # mm/s: the speed at which `rest` has faded to nothing
    rest_lean: float = 120.0  # mm/s² of tilt: a slow ball under this lean is held (none below half of it: ≈ 0.6°–1.2°; 0: no lean asked)


def overrides(text: str) -> dict[str, float]:
    """'k=v,k=v' (the CLIs' --ctl and --kf) as {k: float}."""
    out: dict[str, float] = {}
    for item in (x for x in text.split(",") if x):
        k, sep, v = item.partition("=")
        if not sep:
            raise ValueError(f"{item!r}: not k=v")
        out[k] = float(v)
    return out


TUNABLE = ("e", "v", "u", "omega", "slew", "level", "rest", "rest_v", "rest_lean")  # what a trial may set (tilt_max is the cap's, target `at`)


KF_TUNABLE = ("accel", "bias_walk", "adapt_scale")  # and of the estimator's (control/estimator.py KFSpec): its noise model


def trial_overrides(text: str) -> dict[str, float]:
    """A trial's `ctl` ('k=v,…') as overrides of ControlSpec (TUNABLE) and KFSpec (KF_TUNABLE). ValueError: not one of those,
    or not a positive number (rest and rest_lean may be 0: off)."""
    out = overrides(text)
    for k, v in out.items():
        if k not in TUNABLE + KF_TUNABLE:
            raise ValueError(f"ctl {k!r}: one of {', '.join(TUNABLE + KF_TUNABLE)}")
        if not (math.isfinite(v) and (v > 0 or (v == 0 and k in ("rest", "rest_lean")))):
            raise ValueError(f"ctl {k}={v!r}: want a positive number")
    return out


def gains(spec: ControlSpec, omega: float) -> NDArray[np.float64]:
    """K (4,) of u = −b − K·[e, v, x1 + b, a + b] (the module docstring's plant at the shaper corner `omega`)."""
    A = np.array([[0, 1, 0, 0], [0, 0, 0, 1], [0, 0, -omega, 0], [0, 0, omega, -omega]], float)
    B = np.array([[0], [0], [omega], [0.0]])
    Q = np.diag([1 / spec.e**2, 1 / spec.v**2, 0.0, 0.0])
    R = np.array([[1 / spec.u**2]])
    P = solve_continuous_are(A, B, Q, R)
    return (np.linalg.solve(R, B.T @ P))[0]


def _clip(v: NDArray[np.float64], cap: float) -> NDArray[np.float64]:
    """v shortened to |v| ≤ cap."""
    n = math.hypot(v[0], v[1])
    return v if n <= cap else v * (cap / n)


def at_rest(e: NDArray[np.float64], v: NDArray[np.float64], a: NDArray[np.float64], spec: ControlSpec) -> NDArray[np.float64]:
    """The position error the law acts on: `e` shortened by up to `rest` mm where static friction holds the ball, which is where it is slow (all of
    it at rest, none from `rest_v`) although the plate leans by `a` (none up to half of `rest_lean`, all from it). The filter reads a ball held so
    as a missing acceleration, and chasing the error winds the tilt up until the ball breaks loose and goes past, again and again. A ball that
    rolls freely comes to rest with the plate level, and is chased all the way. Continuous in e, v and a."""
    slow = max(0.0, 1.0 - math.hypot(v[0], v[1]) / spec.rest_v)
    leaning = min(1.0, max(0.0, 2.0 * math.hypot(a[0], a[1]) / spec.rest_lean - 1.0)) if spec.rest_lean > 0 else 1.0
    d = spec.rest * slow * leaning
    n = math.hypot(e[0], e[1])
    return e * (1 - d / n) if n > d else e * 0.0


class Balancer:
    """Policy for host/session/modes.py Balance: (t, estimate) -> pose offset [mm, deg]."""

    a: NDArray[np.float64]  # (2,) mm/s², the tilt streamed
    x1: NDArray[np.float64]  # (2,) mm/s², the shaper's first stage
    w: NDArray[np.float64]  # (2,) mm/s³, ȧ over the last step
    t: float | None

    def __init__(self, k: float, pivot_mm: ArrayLike, spec: ControlSpec = ControlSpec(), lag: float = 0.0):
        """`lag`: the drives' (s), which a path's feedforward leads by."""
        self.k, self.spec, self.lag = k, spec, float(lag)
        self.c = np.asarray(pivot_mm, float)
        self.r = np.asarray(spec.target, float)
        self.a_cap = G_MM / (1 + k) * math.sin(spec.tilt_max * DEG)
        self.w_cap = G_MM / (1 + k) * spec.slew * DEG  # at small tilts
        self.w_level = G_MM / (1 + k) * spec.level * DEG
        self.limits = None  # control/feasible.py CrankLimits, once bound
        self.ref, self.ref_t0, self.ref_ff = None, 0.0, True  # the path followed (set_reference)
        self._set_omega(spec.omega)
        self.reset()

    def _set_omega(self, omega: float) -> None:
        self.omega = float(omega)
        self.K = gains(self.spec, self.omega)

    @property
    def dw(self) -> float:
        """mm/s⁴: what |Δȧ/Δt| stays within on regular ticks (the module docstring)."""
        return 2 * self.omega * self.w_cap

    def bound(self, ik, base, budget: float, v_max: float) -> None:
        """Hold the law to the crank on the host's IK `ik` about pose `base` (control/feasible.py crank_limits: within `budget`
        deg/s², the host's plan room host/safety/accel.py A_PLAN, and the crank's speed ceiling v_max deg/s), stalls included:
        ω is lowered until 4·ω·r fits. Every Balance the host runs is bound; ValueError where the cone cannot be held."""
        self.limits = crank_limits(ik, base, self.c, self.k, self.spec.tilt_max, self.w_cap, budget, v_max)
        self._set_omega(min(self.spec.omega, self.limits.dw / (4 * self.w_cap)))

    def set_target(self, xy: ArrayLike) -> None:
        """Rest the ball at `xy` (mm, plate) from the next tick, instead of a path being followed."""
        r = np.asarray(xy, float)
        if r.shape != (2,) or not np.isfinite(r).all():
            raise ValueError(f"target {xy!r}: two finite mm")
        self.r, self.ref = r, None

    def set_reference(self, path, t0: float, feedforward: bool = True) -> None:
        """Follow `path` (control/reference.py Path) from host time t0 on, instead of the target; without `feedforward` the
        fixed-target law chases the moving point (the baseline). ValueError where the path asks more than the plate gives
        (control/reference.py check: |r̈| ≤ a_cap, |r⃛| ≤ the rate bound, |r⁗| ≤ dw)."""
        check(path, self.a_cap, self.w_cap, self.dw)
        self.ref, self.ref_t0, self.ref_ff = path, float(t0), bool(feedforward)

    def goal(self, t: float) -> np.ndarray:
        """Where the ball should be at host time t (mm, plate): the followed path's point, else the target."""
        if self.ref is not None and t >= self.ref_t0:
            return self.ref.at(t - self.ref_t0)[0]
        return self.r

    def reset(self, t: float | None = None) -> None:
        """Level and at rest, its clock at t (None: from its next call)."""
        self.x1, self.a, self.w = np.zeros(2), np.zeros(2), np.zeros(2)
        self.t = t
        self.h_prev = 0.0  # s, the step before (0: none, the first step does not move)

    def warm(self) -> None:
        """The kernel loaded now (numba: milliseconds, once a process), not on the first tick of the balancing."""
        tilt_pose(0.0, 0.0, float(self.k), float(self.spec.tilt_max), self.c, np.empty(6))

    def _want(self, t: float, est: dict) -> np.ndarray:
        """u, the tilt the law wants from an estimate (inside the cap's disk)."""
        b, r, rd, f0, f1, f2 = est["bias"], self.r, 0.0, 0.0, 0.0, 0.0
        if self.ref is not None and t >= self.ref_t0:
            tau = t - self.ref_t0
            r, rd = self.ref.at(tau)[:2]
            if self.ref_ff:
                f0, f1, f2 = (self.ref.at(tau + self.lag + n / self.omega)[2] for n in range(3))
            else:
                rd = 0.0
        K = self.K
        e = est["pos"] - r
        if self.ref is None:
            e = at_rest(e, est["vel"], self.a, self.spec)
        u = f2 - b - (K[0] * e + K[1] * (est["vel"] - rd) + K[2] * (self.x1 + b - f1) + K[3] * (self.a + b - f0))
        return _clip(u, self.a_cap)

    def __call__(self, t: float, est: dict) -> np.ndarray:
        """The pose for this tick (the module docstring's two steps)."""
        dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        self.t = t
        h = min(dt, 1 / self.omega)
        u, rate = (self._want(t, est), self.w_cap) if est["ok"] else (np.zeros(2), self.w_level)
        self.x1 = self.x1 + _clip(self.omega * h * (u - self.x1), rate * min(h, self.h_prev))
        a = self.a + self.omega * h * (self.x1 - self.a)
        if dt > 0:
            self.w, self.h_prev = (a - self.a) / dt, h
        self.a = a
        pose = np.empty(6)
        tilt_pose(a[0], a[1], float(self.k), float(self.spec.tilt_max), self.c, pose)
        return pose
