"""The balancer: LQR on the estimated ball state, by tilting the plate.

Per plate axis the host's model is a chain of integrators,
    ṗ = v,   v̇ = a + b,   ȧ = w
a: the ball's acceleration the tilt gives, b: the filter's bias
(control/estimator.py), w: the input, how fast the tilt changes. The plate
follows `a` within ~5.5 ms (host/session/simtrial.py fit_lag), so a is the controller's own state and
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
  at the cap, before this limit). Near the center it is loose (28,100 deg/s²
  at s_min), so alone it let every camera frame's correction through as a
  crank spike of ~24,000 deg/s² (#424);
- θ̈ ≤ the crank's bound (`bound`, control/feasible.py: about 4,200 deg/s² for
  golf), so the commanded crank stays within a plan's room A_PLAN as the
  runtime guard reads it: each step's change of w over the guard's own Δt;
- braking before `tilt_max` in discrete time (control/ctlkernel.py cap_brake),
  with all the crank allows: the cap is never reached with the tilt still
  moving (the cap then stopped it in one tick, a 25–57k deg/s² spike).
Without an estimate (no ball yet, or the host forgot a lost one) the tilt
returns to level at up to `level` deg/s within the same limits (`_level`: w
ramps at the step's Δw and stops at level by ctlkernel.stop_rate, #427), the
integral cleared.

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

Following a path (set_reference, control/reference.py): with e = p − r(t) and the velocity and acceleration errors v − ṙ, a + b − r̈, the
chain is the same one in the errors, ė = v − ṙ, (v − ṙ)˙ = a + b − r̈, (a + b − r̈)˙ = w − r⃛, so the same K acts on them, and w = −K·z + r⃛ is the
exact feedforward: the plate then gives the ball the path's acceleration (through the tilt model) and changes it at the path's jerk. Without
r⃛ the error of a sinusoid is what the feedback's lag leaves (ideal plate, 40 mm circle at 2.5 s: 20.6 mm rms; with it 0.08 mm).

Units: mm, s, deg (poses).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.linalg import solve_continuous_are

from control import ctlkernel
from control.reference import check
from control.feasible import crank_limits
from core.units import G_MM
from kin.tilt import about, normal_tilt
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
    #   filter's sustained-load test (control/load.py, KFSpec.load_min, default: 1.23 m/s², no price in the Monte Carlo)
    tilt_max: float = 12.0  # deg, cap on the tilt
    target: tuple[float, float] = (0.0, 0.0)  # mm, where the ball should rest
    guard: float = 0.8  # × a_cap: the braking guard (control/ctlkernel.py step) plans a stop with (0: off)
    allow: float = 1.0  # mm: the overshoot the guard lets a stop take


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
    Q = np.diag([1 / spec.i**2, 1 / spec.e**2, 1 / spec.v**2, 1 / spec.a**2])
    R = np.array([[1 / spec.j**2]])
    P = solve_continuous_are(A, B, Q, R)
    return (np.linalg.solve(R, B.T @ P))[0]


def tilt_for(a: np.ndarray, k: float, tilt_max: float) -> tuple[float, float]:
    """(roll, pitch) deg whose plate gives a ball the plate-frame acceleration a (mm/s²)."""
    n = a * (1 + k) / G_MM  # (sin pitch, −sin roll·cos pitch): the plate normal's tilt
    cap = np.sin(tilt_max * DEG)
    if np.hypot(*n) > cap:
        n = n * cap / np.hypot(*n)
    return normal_tilt(n)


class Balancer:
    """Policy for host/session/simtrial.py Trial: (t, estimate) -> pose."""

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
        self.dw_crank = np.inf  # mm/s⁴: the crank's bound on ẇ (`bound`; inf: none, the ball's limit alone)
        self.limits = None  # control/feasible.py CrankLimits, once bound
        self.ref, self.ref_t0, self.ref_ff = None, 0.0, True  # the path followed (set_reference), its host time t0, its feedforward
        self._zero = np.zeros(2)  # the feedforward of the fixed target (none)
        self.reset()

    def bound(self, ik, base, budget: float, v_max: float) -> None:
        """Hold the law to the crank on the host's IK `ik` about pose `base` (control/feasible.py crank_limits: within `budget`
        deg/s², the host's plan room host/safety/accel.py A_PLAN, and the crank's speed ceiling v_max deg/s). Every Balance the host
        runs is bound (host/session/automodes.py build, host/session/simtrial.py Trial, on its host's legs); ValueError where the
        cone cannot be held."""

        self.limits = crank_limits(ik, base, self.c, self.k, self.spec.tilt_max, self.w_cap, budget, v_max)
        self.dw_crank = float(self.limits.dw)

    def set_target(self, xy) -> None:
        """Rest the ball at `xy` (mm, plate) from the next tick: the error p − r jumps as an offset start does (the approach brake and
        the step's Δw bound hold the motion: control/ctlkernel.py step). The integral stays: it carries the level error, the same at any target.
        A new target replaces a path being followed (set_reference)."""
        r = np.asarray(xy, float)
        if r.shape != (2,) or not np.isfinite(r).all():
            raise ValueError(f"target {xy!r}: two finite mm")
        self.r, self.ref = r, None

    def set_reference(self, path, t0: float, feedforward: bool = True) -> None:
        """Follow `path` (control/reference.py Path: r(τ), ṙ, r̈, r⃛ at τ = t − t0) from host time t0 on, instead of the target. The ball's error
        is p − r(τ); the law sees its velocity relative to ṙ and its acceleration relative to r̈ (so the LQR is the same chain of integrators,
        on the error), and with `feedforward` the path's jerk r⃛ is added to w: the path's acceleration is what the tilt gives, by the tilt
        model (a = g/(1+k)·tilt), and ẇ follows r⃛ — without it the error of a sinusoid is the feedback's lag alone. feedforward False is the
        fixed-target law as it is, chasing the moving point (the same error, no ṙ, r̈, r⃛: the baseline). ValueError where the path asks
        more than the plate gives: |r̈| > a_cap, |r⃛| > w_cap, |r⁗| > the crank's dw (after `bound`); control/reference.py check."""
        check(path, self.a_cap, self.w_cap, self.dw_crank)
        self.ref, self.ref_t0, self.ref_ff = path, float(t0), bool(feedforward)

    def reset(self, t: float | None = None) -> None:
        """Level, at rest, nothing integrated, its clock at t (None: from its next call)."""
        self.a = np.zeros(2)  # mm/s², the acceleration the streamed tilt gives
        self.ie = np.zeros(2)  # mm·s, ∫(p − r)
        self.hold = 0.0  # s the integral's gate (band, speed, not capped) has been open
        self.capped = 0.0  # 1.0: the tilt cap's brake held w last tick (the integral waits)
        self.w = np.zeros(2)  # mm/s³, the rate a changes at (∝ θ̇)
        self.t = t
        self.dt_prev = 0.0  # s, the tick before: a step's change of w is held over the guard's Δt (control/ctlkernel.py step)

    def warm(self) -> None:
        """The kernel loaded now (numba: milliseconds, once a process), not on the first tick of the balancing; the law reset after."""
        est = {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2), "bias": np.zeros(2)}
        self(0.0, est)
        self(1e-3, est)
        self.reset()

    @staticmethod
    def _bias(est: dict) -> np.ndarray:
        """The acceleration the model misses (mm/s²): the filter's bias plus a load that stays (control/load.py)."""
        return est["bias"] if "load" not in est else est["bias"] + est["load"]

    def __call__(self, t: float, est: dict) -> np.ndarray:
        """The pose for this tick: the law (control/ctlkernel.py step) with an estimate, levelling without one."""
        if not est["ok"]:
            return self._level(t)
        dt = 0.0 if self.t is None else t - self.t
        self.t = t
        s, a, ie, w, hold, pose = self.spec, np.empty(2), np.empty(2), np.empty(2), np.empty(2), np.empty(6)
        r, vel, bias, ff, use_ff = self.r, est["vel"], self._bias(est), self._zero, False
        if self.ref is not None and t >= self.ref_t0:  # following a path: the error is p − r(τ), the law's chain is relative to it
            r, rd, rdd, rddd = self.ref.at(t - self.ref_t0)
            if self.ref_ff:
                vel, bias, ff, use_ff = vel - rd, bias - rdd, rddd, True
        ctlkernel.step(
            self.K,
            r,
            est["pos"],
            vel,
            bias,
            self.a,
            self.ie,
            self.w,
            self.hold,
            self.capped,
            float(dt),
            float(self.dt_prev),  # 0 on the first step after a reset: the guard's Δt is then at least dt/2
            float(self.k),
            float(self.a_cap),
            float(self.w_cap),
            float(s.i_band),
            float(s.i_speed),
            float(s.i_dwell),
            float(s.guard),
            float(s.allow),
            float(s.lift),
            float(s.s_min),
            self.dw_crank,
            float(s.tilt_max),
            self.c,
            a,
            ie,
            w,
            hold,
            pose,
            ff,
            use_ff,
        )
        self.a, self.ie, self.w, self.hold, self.capped = a, ie, w, float(hold[0]), float(hold[1])
        if dt > 0:
            self.dt_prev = dt
        return pose

    def _level(self, t: float) -> np.ndarray:
        """No estimate (no ball yet, or a lost one forgotten): the tilt back to level at up to `level` deg/s, the integral cleared.
        w stays the state it is in the law (continuous on loss and on return): each tick it moves toward the return's rate within
        the step's Δw (the crank's dw, unbound the ball's at s_min) over the guard's Δt, and the rate toward level is held to
        ctlkernel.stop_rate of what is left, so it stops on level (#427)."""
        dt = 0.0 if self.t is None else t - self.t
        self.t = t
        self.ie, self.hold, self.capped = np.zeros(2), 0.0, 0.0
        if dt > 0 and (self.a.any() or self.w.any()):
            s, dtp = self.spec, self.dt_prev
            dw = self.dw_crank if np.isfinite(self.dw_crank) else G_MM / (1 + self.k) * s.lift * G_MM / s.s_min
            n, lim = float(np.hypot(*self.a)), dw * (dt + dtp) / 2
            rate = min(G_MM / (1 + self.k) * s.level * DEG, ctlkernel.stop_rate(n, ctlkernel.CAP_BRAKE * dw, max(dt, dtp)))
            if n / dt <= lim and float(np.hypot(*(self.a / dt + self.w))) <= lim:
                # on level this tick (a rate of −a/dt, then 0): each change within a step's Δw
                self.a, self.w = np.zeros(2), np.zeros(2)
            else:
                want = -self.a / n * rate if n > 0 else np.zeros(2)
                d = want - self.w
                nd = float(np.hypot(*d))
                self.w = self.w + (d if nd <= lim else d * lim / nd)
                self.a = self.a + self.w * dt
        if dt > 0:  # every tick, at rest too: the law's first step after it reads the guard's Δt from it
            self.dt_prev = dt
        roll, pitch = tilt_for(self.a, self.k, self.spec.tilt_max)
        return about(self.c, roll, pitch)
