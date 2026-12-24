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
bounded. The law's only limits are the crank's speed and acceleration and the cone the plant certifies reachable
(control/feasible.py): a_cap is the cone's, and `bound` takes ω and r from the crank, the budget spent whole at level (`share` of it
on r, the rest on 4·ω·r) and r read where the plate is (lower toward the cone's edge, where the crank needs more; x1 is kept within
r/ω of a, so |ȧ| ≤ r there too). A law not yet bound does not run.

**The law.** Per axis, with e = p − target, v, and δ1 = x1 + b, δ2 = a + b (b: the acceleration the model misses, the
filter's bias, control/estimator.py):

    ė = v,   v̇ = δ2,   δ̇2 = ω(δ1 − δ2),   δ̇1 = ω(u + b − δ1)

u = −b − K·[e, v, δ1, δ2]: LQR (continuous Riccati) with Bryson weights, the shaper part of the plant the gain is designed
for, so its lag is not a surprise to it. b is also the integral action: a ball held off the target by friction or a level
error reads as a missing acceleration, and the tilt keeps moving until the ball arrives, or b is at the filter's `bias_max`.
So does a ball that static friction holds a few mm off: the tilt winds up until it breaks loose and goes past, every few
seconds (REAL and SIM, 2026-12-14); a ball slow under a leaning plate is held so, and `rest` leaves it where it is (at_rest).
Without a ball (none yet, or a lost one forgotten) u = −b with the b the caller has learnt of the plate, 0 when it has learnt none: the plate goes to
where a ball put on it stays, at up to `level` deg/s.

**The way.** The ball is led along one way at a time: planned to a new target or past it (set_target, throw: control/pointplan.py), or a path to follow
(set_path, control/reference.py). Each says where the ball is to be, r(τ), with its speed ṙ and acceleration r̈: e = p − r(τ), and the velocity is relative
to ṙ. The feedforward is r̈ taken ahead by what each stage lags: a follows r̈(τ + lag), x1 r̈(τ + lag + 1/ω), u r̈(τ + lag + 2/ω) (lag: the drives',
s), so on the way δ1 = δ2 = 0 and the feedback has nothing to correct. At its end the ball rests on the target, a path's own end point.

Along a path the ball's own two numbers, as the filter has learnt them (`led`, control/estimator.py), are taken as they will be and not as they are now, in b:
its resistance to rolling, which turns with its motion, off r̈ at each of those times, and its answer to the tilt in x1, a and u. A change of the path too
sharp for the rate bound is drawn out (`eased`).

The tilt that a path asks for turns with the ball. A ball that has fallen behind would be caught up with by more tilt than the rate bound can turn: it turns
late, and throws the ball outward. So one more than `near` off its path is brought back as one that far off, and one more than `join` off it (a hand held it)
is led onto it anew from where it is.

**Where the plate turns.** A ball rolling on a plate that pitches by θ about a point h below its top obeys (Lagrange, per
axis; s along the plate, r the ball's radius) (1+k)·s̈ = (h + (1+k)·r)·θ̈ + s·θ̇² − g·sin θ. So every tilt turns about the
point h = −(1+k)·r, i.e. (1+k)·r above the top (`pivot`, plate frame): the θ̈ term vanishes and the filter's input model
(gravity alone) holds, exactly so per axis (both tilted, Ry·Rx also twists the plate about its normal: second order). The
pivot costs a translation (I − R)·c: ~15 mm at 12°, ~30 mm at 23°.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.linalg import solve_continuous_are

from control.ctlkernel import tilt_pose
from control.estimator import resistance
from control.feasible import crank_limits
from control.pointplan import PointPlan, onward, plan, throw
from control.reference import Path, check, eased
from core.angle import DEG
from core.units import G_MM

REST_DEG = 0.02  # deg: a plate this near the tilt it goes to without a ball is there (`rests`)
ON_WAY_MM = 25.0  # mm: a ball this near the way's point follows it (a push takes it farther: the next way then starts from the ball)


@dataclass(frozen=True)
class ControlSpec:
    e: float = 4.0  # mm } Bryson weights: errors of equal cost
    v: float = 100.0  # mm/s
    u: float = 100.0  # mm/s² of tilt (≈ 0.9° for a solid ball)
    share: float = 0.04  # of the crank's acceleration budget, on the tilt rate's own term (control/feasible.py); the rest sets the shaper's ω
    level: float = 10.0  # deg/s, the rate back to rest without an estimate (no faster than the rate bound)
    target: tuple[float, float] = (0.0, 0.0)  # mm, where the ball should rest
    rest: float = 8.0  # mm: a ball this close to its target that is slow under a leaning plate is left where it is (at_rest; 0: off)
    rest_v: float = 30.0  # mm/s: the speed at which `rest` has faded to nothing
    rest_lean: float = 120.0  # mm/s² of tilt: a slow ball under this lean is held (none below half of it: ≈ 0.6°–1.2°; 0: no lean asked)
    plan: float = 0.5  # of the cap: the acceleration the way to a new rest point asks of the ball (control/pointplan.py; 0: the target steps)
    plan_jerk: float = (
        0.4  # of the rate bound: the jerk (tilt rate) the way asks (0.4: docs/balance-limits.md, the plan_jerk sweep)
    )
    plan_v: float = 1000.0  # mm/s: the ball's speed on the way
    near: float = 5.0  # mm: this near its path a ball is brought back in full whatever the path asks of the plate (`The way`)
    join: float = 50.0  # mm: one farther off than this is led onto the path anew, from where it is (a run of the F tests ends at 40)


def overrides(text: str) -> dict[str, float]:
    """'k=v,k=v' (the CLIs' --ctl and --kf) as {k: float}."""
    out: dict[str, float] = {}
    for item in (x for x in text.split(",") if x):
        k, sep, v = item.partition("=")
        if not sep:
            raise ValueError(f"{item!r}: not k=v")
        out[k] = float(v)
    return out


TUNABLE = (
    "e",
    "v",
    "u",
    "share",
    "level",
    "rest",
    "rest_v",
    "rest_lean",
    "plan",
    "plan_jerk",
    "plan_v",
    "near",
    "join",
)  # what a trial may set (the cone is the plant's, target `at`)


KF_TUNABLE = (
    "accel",
    "bias_walk",
    "bias_max",
    "roll_max",
    "answer_max",
    "adapt_scale",
)  # and of the estimator's (control/estimator.py KFSpec): its noise model


def trial_overrides(text: str) -> dict[str, float]:
    """A trial's `ctl` ('k=v,…') as overrides of ControlSpec (TUNABLE) and KFSpec (KF_TUNABLE). ValueError: not one of those,
    or not a positive number (rest, rest_lean, plan, roll_max and answer_max may be 0: off; share is below 1)."""
    out = overrides(text)
    for k, v in out.items():
        if k not in TUNABLE + KF_TUNABLE:
            raise ValueError(f"ctl {k!r}: one of {', '.join(TUNABLE + KF_TUNABLE)}")
        if not (
            math.isfinite(v) and (v > 0 or (v == 0 and k in ("rest", "rest_lean", "plan", "roll_max", "answer_max")))
        ):
            raise ValueError(f"ctl {k}={v!r}: want a positive number")
        if k == "share" and not v < 1:
            raise ValueError(f"ctl share={v!r}: a fraction of the crank's budget, below 1")
        if k in ("plan", "plan_jerk") and not v <= 1:
            raise ValueError(f"ctl {k}={v!r}: a fraction of the plate's bound, at most 1")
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


def at_rest(
    e: NDArray[np.float64], v: NDArray[np.float64], a: NDArray[np.float64], spec: ControlSpec
) -> NDArray[np.float64]:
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

    omega: float  # rad/s, the shaper's corner (two stages: ~2/ω of lag), once shaped
    w_cap: float  # mm/s³, the tilt's rate bound r valid in the whole cone, once shaped (bound: it is higher nearer level, `rate_at`)

    def __init__(self, k: float, pivot_mm: ArrayLike, cone: float, spec: ControlSpec = ControlSpec(), lag: float = 0.0):
        """`cone`: the tilt (deg) the plant certifies reachable about the pivot (plant/plant.py tilt_cap); `lag`: the drives' (s),
        which a path's feedforward leads by. It runs once bound (or shaped)."""
        if not (math.isfinite(cone) and 0 < cone < 90):
            raise ValueError(f"cone {cone!r}: a tilt in (0, 90) deg")
        self.k, self.spec, self.lag, self.cone = k, spec, float(lag), float(cone)
        self.c = np.asarray(pivot_mm, float)
        self.r = np.asarray(spec.target, float)
        self.a_cap = G_MM / (1 + k) * math.sin(cone * DEG)
        self.w_level = G_MM / (1 + k) * spec.level * DEG
        self.limits = None  # control/feasible.py CrankLimits, once bound
        self.K = None
        self.reset()

    def shape(self, omega: float, w_cap: float) -> None:
        """The shaper's corner ω (rad/s) and one rate bound r (mm/s³) for the whole cone: a test's own (`bound` reads the crank's)."""
        self.omega, self.w_cap = float(omega), float(w_cap)
        self.K = gains(self.spec, self.omega)

    def rate_at(self, a_norm: float, h: float) -> float:
        """mm/s³: the rate bound for a step of h s from |a| = a_norm (bound: the crank's there, control/feasible.py; shaped: w_cap)."""
        return self.w_cap if self.limits is None else self.limits.rate_at(a_norm, h)

    @property
    def dw(self) -> float:
        """mm/s⁴: what |Δȧ/Δt| stays within on regular ticks (the module docstring)."""
        return 2 * self.omega * self.w_cap

    def bound(self, ik, base, budget: float, v_max: float) -> None:
        """Shape the law on the crank of the host's IK `ik` about pose `base` (control/feasible.py crank_limits: within `budget`
        deg/s², the host's plan room host/safety/accel.py A_PLAN, and the crank's speed ceiling v_max deg/s), stalls included:
        r is the crank's, and ω is what 4·ω·r = dw leaves. Every Balance the host runs is bound; ValueError where the cone cannot be held."""
        limits = crank_limits(ik, base, self.c, self.k, self.cone, self.spec.share, budget, v_max)
        self.shape(limits.omega, limits.w_cap)
        self.limits = limits

    def set_target(self, xy: ArrayLike) -> None:
        """Rest the ball at `xy` (mm, plate) from the next tick, instead of the path being followed: the way there goes on from the path's."""
        r = np.asarray(xy, float)
        if r.shape != (2,) or not np.isfinite(r).all():
            raise ValueError(f"target {xy!r}: two finite mm")
        self.r, self.way_due, self.thrown = r, True, None

    def throw(self, xy: ArrayLike, v: ArrayLike) -> None:
        """From the next tick take the ball, at rest, through `xy` (mm, plate) at the velocity `v` (mm/s), and there let go of it: from then on it is to rest at
        `xy`, and the feedback alone stops it, as after a flick (mode H of the ball tests, control/balltests.py). A plate that cannot give v gives less: every
        bound of the law holds on the way."""
        vel = np.asarray(v, float)
        if vel.shape != (2,) or not np.isfinite(vel).all() or not vel.any():
            raise ValueError(f"throw {v!r}: two finite mm/s, not both 0")
        self.set_target(xy)
        self.thrown = vel

    def check_path(self, path: Path, reach: float) -> None:
        """Infeasible (control/reference.py check), with the numbers, where `path` leaves `reach` mm or needs more tilt than the cone. Milliseconds:
        before the run, not in a tick (`set_path` then finds `eased`'s answer)."""
        check(eased(path, self.w_cap), self.a_cap, reach)

    def set_path(self, path: Path, t0: float) -> None:
        """Follow `path`, one that `check_path` let pass, from host time t0 on (at rest where it starts until then), its sharp changes `eased` to the
        rate bound, then rest the ball where it ends."""
        self.r = path.at(path.duration)[0]
        self.way, self.way_t0, self.way_due = eased(path, self.w_cap), float(t0), False
        self.walked = self.thrown = None

    @property
    def path(self) -> Path | None:
        """The path being followed: an order, as the target is, where a way to the target is only how the law goes there."""
        return self.way if isinstance(self.way, Path) and not self.way_due else None

    def goal(self, t: float) -> np.ndarray:
        """Where the ball should be at host time t (mm, plate): the followed path's point, else the target."""
        return self.r if self.path is None else self.path.at(t - self.way_t0)[0]

    def reset(self, t: float | None = None) -> None:
        """Level and at rest, its clock at t (None: from its next call)."""
        self.x1, self.a, self.w = np.zeros(2), np.zeros(2), np.zeros(2)
        self.t = t
        self.h_prev = 0.0  # s, the step before (0: none, the first step does not move)
        self.way: PointPlan | Path | None = None  # what the ball is led along, from way_t0
        self.way_t0, self.way_due = 0.0, True  # (due: planned at the next tick, _way)
        self.walked: PointPlan | Path | None = None  # the last to end, until the next, a ball lost or a reset
        self.thrown = None  # mm/s: the next way is to go past the target at this velocity (`throw`)

    def warm(self) -> None:
        """The kernel loaded now (numba: milliseconds, once a process), not on the first tick of the balancing."""
        tilt_pose(0.0, 0.0, float(self.k), self.cone, self.c, np.empty(6))

    def _rest(self, est: dict) -> NDArray[np.float64]:
        """The tilt of a plate with no ball to balance: the one that holds a ball still by the `bias` in `est`, else its base's level (inside the cap's disk)."""
        return _clip(-np.asarray(est.get("bias", (0.0, 0.0)), float), self.a_cap)

    def coast(self, est: dict) -> tuple[np.ndarray, np.ndarray]:
        """Where the ball of `est` is, and how fast (mm, mm/s), once the plate has gone to rest from now on (a call with no ball, `_rest`). As the ball feels
        them (+ bias), the tilt a stands for what the drives and the second stage lag; then the first stage x1 falls to 0 at `level` deg/s within
        T = |x1|/w_level: ∫x1 = x1·T/2, ∬x1 = x1·T²/3."""
        rest = self._rest(est)
        a, x1 = self.a - rest, self.x1 - rest
        T, late = math.hypot(x1[0], x1[1]) / min(self.w_level, self.w_cap), self.lag + 1 / self.omega
        v = est["vel"] + a * late
        return est["pos"] + est["vel"] * late + a * late * late / 2 + v * T + x1 * T * T / 3, v + x1 * T / 2

    def rests(self, est: dict) -> bool:
        """Whether the plate has gone to rest, as a call with no ball (`est`) asks."""
        return math.dist(self.a, self._rest(est)) <= G_MM / (1 + self.k) * REST_DEG * DEG

    def _way(self, t: float, est: dict) -> None:
        """The way the ball is on to the rest point, where one is due (a new target, a ball (re)found): through it when it is `thrown`, else to rest there."""
        if self.way_due and self.thrown is not None:
            self.way, self.way_t0 = throw(est["pos"], self.r, self.thrown, self.a_cap), t
            self.walked = self.thrown = None
        elif self.way_due:
            self._planned(t, est)
        self.way_due = False
        if self.path is not None and math.dist(est["pos"], self.goal(t)) > self.spec.join:
            self.way = self.path.join(t - self.way_t0, *map(float, est["pos"]))
        if self.way is not None and t - self.way_t0 > self.way.duration:
            self.way_due = isinstance(self.way, Path) and self.way.joined is not None  # (joined late it may not have come to its end)
            self.way, self.walked = None, None if self.way.thrown else self.way

    def _planned(self, t: float, est: dict) -> None:
        """A way to rest at the target, where `plan` asks for it (0: none, the target steps): on from the way being walked or the end of the one walked
        last (the plate may still lean to stop the ball there), or from where the ball is now when there is none, the ball is more than ON_WAY_MM off it,
        or `onward` finds none that stays on the plate."""
        if self.spec.plan <= 0:
            self.way = None
            return
        a_max, j_max = self.spec.plan * self.a_cap, self.spec.plan_jerk * self.w_cap
        tau, on = t - self.way_t0, self.way or self.walked
        if on is not None and math.dist(est["pos"], on.at(tau)[0]) > ON_WAY_MM:
            on = None
        # (the same target told again: the way to it goes on, unless it is a throw's, which would not stop there)
        if on is None or on.thrown or on.target is None or not np.array_equal(on.target, self.r):
            on = on and onward(on, tau, self.r, a_max, j_max, self.spec.plan_v)
            self.way = on or plan(est["pos"], est["vel"], self.r, a_max, j_max, self.spec.plan_v)
            self.way_t0, self.walked = t, None

    def _want(self, t: float, est: dict, rate: float) -> np.ndarray:
        """u, the tilt the law wants from an estimate (inside the cap's disk), the plate's tilt rate bound by `rate` mm/s³."""
        r, rd, f0, f1, f2 = self.r, 0.0, 0.0, 0.0, 0.0
        self._way(t, est)
        b, roll, answer = est.get("led") or (est["bias"], 0.0, 1.0)
        if (way := self.way) is not None:
            tau = t - self.way_t0
            r, rd = way.at(tau)[:2]
            f0, f1, f2 = (at[2] - resistance(at[1], roll) for at in (way.at(tau + self.lag + n / self.omega) for n in range(3)))
        K = self.K
        assert K is not None  # (shaped: __call__)
        e = est["pos"] - r
        if way is None:
            e = at_rest(e, est["vel"], self.a, self.spec)
        elif isinstance(way, Path):
            left = rate * answer - math.dist(f0, f2) * self.omega / 2
            e = _clip(e, max(left / (K[0] * math.hypot(K[1], K[0] ** 0.5)), self.spec.near))
        x1, a = self.x1 * answer, self.a * answer
        u = (f2 - b - (K[0] * e + K[1] * (est["vel"] - rd) + K[2] * (x1 + b - f1) + K[3] * (a + b - f0))) / answer
        return _clip(u, self.a_cap)

    def __call__(self, t: float, est: dict) -> np.ndarray:
        """The pose for this tick (the module docstring's two steps)."""
        if self.K is None:
            raise RuntimeError("Balancer: not bound to a crank (bound) nor shaped: it has no rate bound to run within")
        dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        self.t = t
        h = min(dt, 1 / self.omega)
        r = self.rate_at(math.hypot(self.a[0], self.a[1]), h)
        if not est["ok"] and (self.path is None or t - self.way_t0 > self.path.duration):
            self.way = self.walked = self.thrown = None  # (a path is an order, and goes on without the ball)
            self.way_due = True  # (a ball found again: from where it is found)
        u, rate = (self._want(t, est, r), r) if est["ok"] else (self._rest(est), min(self.w_level, r))
        self.x1 = self.x1 + _clip(self.omega * h * (u - self.x1), rate * min(h, self.h_prev))
        self.x1 = self.a + _clip(
            self.x1 - self.a, r / self.omega
        )  # (|ȧ| = ω·|x1 − a| ≤ r where r has come down: farther out)
        a = self.a + self.omega * h * (self.x1 - self.a)
        if dt > 0:
            self.w, self.h_prev = (a - self.a) / dt, h
        self.a = a
        pose = np.empty(6)
        tilt_pose(a[0], a[1], float(self.k), self.cone, self.c, pose)
        return pose
