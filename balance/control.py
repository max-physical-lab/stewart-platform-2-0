"""The balancer: LQR on the estimated ball state, by tilting the plate.

Per plate axis the host's model is a chain of integrators,
    ṗ = v,   v̇ = a + b,   ȧ = w
a: the ball's acceleration the tilt gives, b: the filter's bias
(balance/estimator.py), w: the input, how fast the tilt changes. The plate
follows `a` within ~5.5 ms (balance/loop.py fit_lag), so a is the controller's own state and
the tilt it streams is continuous: the servos follow it, and the host's
belief of the pose (sensor, filter) stays true. A step in the tilt instead
overshoots ~20 % and, through a wrong belief, corrupts the estimate it is
computed from (tried: the loop chatters at the cap).
With z = [∫(p − r), p − r, v, a + b] the law is w = −K·z: LQR, K from the
continuous Riccati equation, Bryson weights Q = diag(1/i², 1/e², 1/v², 1/a²),
R = 1/j². The integral removes what the filter's bias has not learned yet
(the bias learns a level error over seconds); it runs only within `i_band`
of the target and not at the tilt cap (no windup).

Limits on w, so the servos follow and the ball stays on the plate:
- `slew`: |θ̇| (both limits map w to θ via the small-angle slope g/(1+k):
  ~2 % loose at 12°);
- θ̈ ≤ lift·g/max(s, s_min): the plate under a ball s mm from the center
  falls at s·θ̈; past g the ball leaves it (0.7–1.2 mm hops at reversals and
  at the cap, before this limit). Near the center it is loose, so the
  limit never acts on the loop's own small, fast corrections;
- braking before `tilt_max`: the outward rate ≤ √(2·θ̈_max·room left).
Without an estimate (no ball yet, or the host forgot a lost one) the tilt
returns to level at `level` deg/s and the integral is cleared.

The acceleration maps to the tilt exactly (yaw 0, R = Ry(pitch)·Rx(roll)):
    a = g/(1+k)·(sin pitch, −sin roll·cos pitch),
capped at `tilt_max` (the plate's normal within that cone).

Where the plate turns matters as much as how far. A ball rolling on a plate
that pitches by θ about a point h below its top obeys (Lagrange, per axis;
s along the plate, r the ball's radius)
    (1+k)·s̈ = (h + (1+k)·r)·θ̈ + s·θ̇² − g·sin θ.
The pose's own origin is 43 mm under the top: a brisk tilt (θ̈ ~ 100 rad/s²)
would throw the ball at ~5 m/s², four times what the tilt itself gives. So
every tilt turns about the point h = −(1+k)·r, i.e. (1+k)·r above the top
(`pivot`, plate frame): the θ̈ term vanishes and the filter's input model
(gravity alone) holds. Exactly so per axis; with both tilted, Ry·Rx also
twists the plate about its normal at −sin(roll)·θ̇_pitch (a 6° pitch ramp
at 10° roll: ~15 mm/s on a ball 60 mm out, vs 2.9 at 0° and 94 about the
pose origin). A torsion-free tilt would make it second-order; not needed
yet. The pivot costs a translation (I − R)·c: ~15 mm at 12°.

Units: mm, s, deg (poses).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.linalg import solve_continuous_are

from . import ctlkernel
from .estimator import G_MM
from kin.crank import pose_rotation
from core.angle import DEG


@dataclass(frozen=True)
class ControlSpec:
    i: float = 3.0  # mm·s } Bryson weights: errors of equal cost
    e: float = 10.0  # mm
    v: float = 200.0  # mm/s
    a: float = 1000.0  # mm/s²
    j: float = 5e3  # mm/s³ (the tilt's rate)
    slew: float = 100.0  # deg/s, cap on the tilt's rate
    level: float = 10.0  # deg/s, back to level without an estimate
    lift: float = 0.5  # × g: the plate under a ball s mm out falls at s·θ̈; past g the ball
    #   hops off (0.7–1.2 mm at the cap and at reversals), so θ̈ ≤ lift·g/max(s, s_min)
    s_min: float = 10.0  # mm
    i_band: float = 10.0  # mm: the integral runs only this close to the target ...
    i_dwell: float = 0.0  # s: ... and only after both have held this long (0: at once)
    i_speed: float = 1e9  # mm/s: ... and only while the ball is slower than this (off). PROFILES["windy"]: band 40, speed 60,
    #   dwell 0.15 s lifts the constant-load limit 0.48 → 1.04 m/s² at a price (docs/balance-limits.md); superseded by the
    #   filter's sustained-load test (balance/load.py, KFSpec.load_min, default: 1.23 m/s², no price in the Monte Carlo)
    tilt_max: float = 12.0  # deg, cap on the tilt
    target: tuple[float, float] = (0.0, 0.0)  # mm, where the ball should rest
    guard: float = 0.8  # × a_cap: the braking _guard plans a stop with (0: off)
    allow: float = 1.0  # mm: the overshoot _guard lets a stop take
    antiwindup: bool = False  # the tilt state follows what a shield downstream executed (Balancer.executed)


PROFILES: dict[str, dict[str, float]] = {
    # a load that stays (wind, a tilted table): the integral works over 40 mm, below 60 mm/s, after 0.15 s of both. Constant-load
    # limit 0.48 → 1.04 m/s²; the price (1000 paired Monte Carlo trials): pushes' settle median +0.01 s but their p90 +0.58 s
    # (the large ones, 450–780 mm/s² for ~0.45 s, 0.6 → 1.4 s), 1 trial in 1000 not settling (docs/balance-limits.md)
    "windy": {"i_band": 40.0, "i_speed": 60.0, "i_dwell": 0.15},
}


def overrides(text: str) -> dict:
    """'k=v,k=v' (the CLIs' --ctl and --kf) as {k: float}; a bare PROFILES name stands for its fields
    ('windy,guard=0': the profile first, the explicit fields over it)."""
    out: dict = {}
    for item in (x for x in text.split(",") if x):
        if "=" in item:
            k, v = item.split("=")
            out[k] = float(v)
        elif item in PROFILES:
            out.update(PROFILES[item])
        else:
            raise ValueError(f"{item!r}: not k=v and not a profile ({', '.join(PROFILES)})")
    return out


def gains(spec: ControlSpec) -> np.ndarray:
    """K (4,) of w = −K·[∫(p − r), p − r, v, a + b] for the integrator chain."""
    A = np.diag([1.0, 1.0, 1.0], 1)
    B = np.array([[0], [0], [0], [1.0]])
    Q = np.diag([1 / spec.i ** 2, 1 / spec.e ** 2, 1 / spec.v ** 2, 1 / spec.a ** 2])
    R = np.array([[1 / spec.j ** 2]])
    P = solve_continuous_are(A, B, Q, R)
    return (np.linalg.solve(R, B.T @ P))[0]


def tilt_for(a: np.ndarray, k: float, tilt_max: float) -> tuple[float, float]:
    """(roll, pitch) deg whose plate gives a ball the plate-frame acceleration a (mm/s²)."""
    n = a * (1 + k) / G_MM  # (sin pitch, −sin roll·cos pitch): the plate normal's tilt
    cap = np.sin(tilt_max * DEG)
    if np.hypot(*n) > cap:
        n = n * cap / np.hypot(*n)
    pitch = np.arcsin(n[0])
    roll = np.arcsin(-n[1] / np.cos(pitch))
    return roll / DEG, pitch / DEG


def _clip(v: np.ndarray, cap: float) -> np.ndarray:
    n = np.hypot(*v)
    return v if n <= cap else v * cap / n


def pivot(plant) -> np.ndarray:
    """The point (plate frame, mm) a tilt turns about: (1+k)·r above the plate top."""
    b = plant.ball
    return np.array([0.0, 0.0, plant.plate_top + (1 + b.k) * b.radius * 1e3])


class Balancer:
    """Policy for balance/loop.py Trial: (t, estimate) -> pose."""

    a: np.ndarray  # (2,) mm/s²
    ie: np.ndarray
    w: np.ndarray
    hold: float
    t: float | None

    def __init__(self, k: float, pivot_mm, spec: ControlSpec = ControlSpec()):
        self.k, self.spec = k, spec
        self.K = gains(spec)
        self.r = np.asarray(spec.target, float)
        self.c = np.asarray(pivot_mm, float)
        self.a_cap = G_MM / (1 + k) * np.sin(spec.tilt_max * DEG)
        self.w_cap = G_MM / (1 + k) * spec.slew * DEG  # at small tilts
        self.reset()

    def reset(self, t: float | None = None) -> None:
        """Level, at rest, nothing integrated, its clock at t (None: from its next call)."""
        self.a = np.zeros(2)  # mm/s², the acceleration the streamed tilt gives
        self.ie = np.zeros(2)  # mm·s, ∫(p − r)
        self.hold = 0.0  # s the integral's gate (band, speed, not capped) has been open
        self.w = np.zeros(2)  # mm/s³, the rate a changes at (∝ θ̇)
        self.t = t

    def executed(self, roll: float, pitch: float) -> None:
        """The tilt (deg) of this tick's own command as a shield downstream let it through (its clip only: what a
        caller adds on top, a residual, is not this law's state): with spec.antiwindup the state a follows it and the
        tilt rate stops pushing past it (balance/ctlkernel.py executed); without, the law keeps integrating toward
        what it asked (windup against the clip)."""
        if self.spec.antiwindup:
            self.a, self.w = np.array(self.a, float), np.array(self.w, float)
            ctlkernel.executed(self.a, self.w, float(roll), float(pitch), float(self.k))

    def _guard(self, w: np.ndarray, e: np.ndarray, est: dict) -> np.ndarray:
        """Brake in time. The linear law is blind to the tilt's rate cap: it arrives at the target too fast to be
        stopped there and overshoots (60 mm: by 6 mm, settling 0.2 s after first arriving). Closing on the target
        at vc, braking at b = guard·a_cap needs vc²/2b to stop, plus vc·t_r/2 while the jerk cap takes the
        acceleration from where it is to −b (t_r); if that is more than the |e| + allow left, the jerk is set to
        brake as hard as allowed, in proportion over the last 5 mm of shortfall."""
        n = np.hypot(*e)
        if n < 1e-9:
            return w
        u = e / n  # away from the target
        vc = -est["vel"] @ u
        if vc <= 0:
            return w
        b = self.spec.guard * self.a_cap
        t_r = max(0.0, b - (self.a + self._bias(est)) @ u) / self.w_cap
        short = vc ** 2 / (2 * b) + vc * t_r / 2 - (n + self.spec.allow)
        return w + max(0.0, self.w_cap * min(1.0, short / 5.0) - w @ u) * u

    @staticmethod
    def _bias(est: dict) -> np.ndarray:
        """The acceleration the model misses (mm/s²): the filter's bias plus a load that stays (balance/load.py)."""
        return est["bias"] if "load" not in est else est["bias"] + est["load"]

    def __call__(self, t: float, est: dict) -> np.ndarray:
        """With an estimate: balance/ctlkernel.py step, `_call_py`'s operations in numba (tests/test_ctlkernel.py)."""
        if not est["ok"]:
            return self._call_py(t, est)
        dt = 0.0 if self.t is None else t - self.t
        self.t = t
        s, a, ie, w, hold, pose = self.spec, np.empty(2), np.empty(2), np.empty(2), np.empty(1), np.empty(6)
        bias = self._bias(est)
        ctlkernel.step(self.K, self.r, est["pos"], est["vel"], bias, self.a, self.ie, self.w, self.hold, float(dt), float(self.k),
                       float(self.a_cap), float(self.w_cap), float(s.i_band), float(s.i_speed), float(s.i_dwell), float(s.guard),
                       float(s.allow), float(s.lift), float(s.s_min), float(s.tilt_max), self.c, a, ie, w, hold, pose)
        self.a, self.ie, self.w, self.hold = a, ie, w, float(hold[0])
        return pose

    def _call_py(self, t: float, est: dict) -> np.ndarray:
        """`__call__` in numpy: the reference, and the step without an estimate."""
        dt = 0.0 if self.t is None else t - self.t
        self.t = t
        if est["ok"]:
            e = est["pos"] - self.r
            capped = np.hypot(self.a[0], self.a[1]) >= self.a_cap * 0.999
            if np.hypot(*e) < self.spec.i_band and np.hypot(*est["vel"]) < self.spec.i_speed and not capped:  # conditional integration: no windup
                self.hold += dt
                if self.hold >= self.spec.i_dwell:
                    self.ie = self.ie + e * dt
            else:
                self.hold = 0.0
            z = np.stack([self.ie, e, est["vel"], self.a + self._bias(est)])  # (4 states, 2 axes)
            w = -self.K @ z
            if self.spec.guard > 0:
                w = self._guard(w, e, est)
            theta_dd = self.spec.lift * G_MM / max(np.hypot(*est["pos"]), self.spec.s_min)  # rad/s²
            dw = G_MM / (1 + self.k) * theta_dd  # mm/s⁴
            w = _clip(w, self.w_cap)
            n = np.hypot(self.a[0], self.a[1])
            if n > 0:  # brake before the tilt cap: outward rate ≤ √(2·dw·room left)
                u = self.a / n
                excess = w @ u - np.sqrt(2 * dw * max(0.0, self.a_cap - n))
                if excess > 0:
                    w = w - excess * u
            self.w = self.w + _clip(w - self.w, dw * dt)
            self.a = _clip(self.a + self.w * dt, self.a_cap)
        elif self.a.any() or self.ie.any():  # nothing to balance: level, gently
            step = G_MM / (1 + self.k) * self.spec.level * DEG * dt
            n = np.hypot(*self.a)
            self.a = self.a * max(0.0, 1 - step / n) if n > 0 else self.a
            self.w, self.ie, self.hold = np.zeros(2), np.zeros(2), 0.0
        roll, pitch = tilt_for(self.a, self.k, self.spec.tilt_max)
        return np.array([*(self.c - pose_rotation(roll, pitch, 0) @ self.c), roll, pitch, 0])
