"""The balancer: where to tilt the plate, from the estimate of the ball, as a command the drives can follow by construction.

Units: mm, s, deg (poses). A tilt is held as the ball's plate-frame acceleration a it gives (mm/s², 2-vector;
a = g/(1+k)·(sin pitch, −sin roll·cos pitch), control/ctlkernel.py tilt_pose), so the tilt cap is a disk |a| ≤ a_cap.

**The command shaper.** The law does not stream the tilt it wants (u) but a state that follows it:

    x1 ← x1 + (1 − e^{−ωh})·(u − x1)     (this step no longer than r·min(h, h of the tick before))
    a  ← a  + (1 − e^{−ωh})·(x1 − a)     → the plate

h = min(dt, 1/ω), r the tilt-rate bound in a-units. The factor is the exact step of a held input, so a long tick lags as the continuous stage does — the explicit ω·h removes that lag as ωh → 1 (#2020). ω·h ≤ 1, so each step is a convex combination, and with |u| ≤ a_cap:

- |x1|, |a| ≤ a_cap: the cap is never crossed, with no clamp and no braking rule;
- |ȧ| ≤ r;
- the change of ȧ between two ticks, read as the runtime guard reads it (Δv over (dt + dt_prev)/2,
  host/safety/accel.py), is ≤ 2·ω·r on regular ticks and ≤ 4·ω·r around a stall longer than 1/ω.

So whatever the estimate does (camera noise, a jump, a ball lost and found, a target moved) the plate's acceleration stays
bounded. The law's only limits are the crank's speed and acceleration and the cone the plant certifies reachable
(control/feasible.py): a_cap is the cone's, and `bound` takes ω and r from the crank, at level all the speed the daemon lets a balance have (r) and all
the acceleration a plan may (2·ω·r and the rate's own term), and r read where the plate is (lower toward the cone's edge, where the crank needs more; x1 is kept within
r/ω of a, so |ȧ| ≤ r there too). A law not yet bound does not run.

**The law.** The feedback u goes through one more stage, x0 ← x0 + c·h·(u − x0), and what the shaper follows is x0 and the way's feedforward. Per
axis, with e = p − target, v, and δ0 = x0 + b, δ1 = x1 + b, δ2 = a + b (b: the acceleration the model misses):

    ė = v,   v̇ = δ2,   δ̇2 = ω(δ1 − δ2),   δ̇1 = ω(δ0 − δ1),   δ̇0 = c(u + b − δ0)

u = −b − K·[e, v, δ0, δ1, δ2]: LQR (continuous Riccati) with Bryson weights, all three stages part of the plant the gain is designed
for, so their lag is not a surprise to it. b is also the integral action: the pull of the plate and of the place the ball is at, and its drag.

The stage x0 (corner c, `calm`; a ball that friction holds goes past it) is there for the machine, not for the ball: above some 5 Hz a tilt hardly moves
the ball any more, and the plate sways on its legs (plant/sway.py), each machine at frequencies of its own. A feedback that fades there cannot keep such a
sway going, whatever its frequency is. The
feedforward has no part in that loop and does not go through x0: the plate leads the ball along its way as fast as the crank can.

A ball that follows a path closely enough gets a gentler feedback (`_gain`). A tennis ball's felt changes its speed by some 15 mm/s all the time, and the
firm gain answers each of these bumps with a tilt that shakes the plate at 1.5 to 6 Hz and gains the ball little. So how far the ball has been off its path
over the last AHEAD_S (rms) sets the gain: gentle within NEAR_OFF_MM[0], whose weights make a tilt that turns fast cost (`turn`), firm from NEAR_OFF_MM[1] on
and as a path begins. A ball that goes to a point or is pushed has no such room: there the gain is the firm one.

b is what will pull when the plate gets to answer, `_late` s from now, not what pulls now: a ball that rolls has left the bump it is on by then, and a
tilt against that bump would only shake it. So the pull of the place fades toward the plate's level with the way rolled until then. The ball's own
pull (`heavy`) does not fade: it is turned by the way the ball will have rolled until then, which at its speed now is known.
Without a ball (none yet, or a lost one forgotten) the plate goes to where a ball put on it stays, by the `level` the last one showed, at up to
`level` deg/s.

**A ball that friction holds** (`lies`). Its place says nothing about the tilt it needs, so there is nothing for the feedback to follow:

- where it is to rest (`_stays`: it lies within NEAR_MM of there, or rolls so slowly that its drag stops it there) it is left to its friction: u = −(pull + heavy), the
  tilt under which nothing pulls it (the ball's own pull pulls it lying still like any other). The plate stands still, and what is not known of the pull is held by the friction as long as it is less;
- anywhere else it is pushed toward where it is to be, by the feedback and PUSH mm/s³ more, until it comes loose. Never so hard that the plate, once the
  camera shows the ball roll, could not take it back before it is PAST_MM past (`most`): a push against a hand that holds the ball stays within that too, so
  it counts from the plate's level, not from what the ball's place is taken to pull. Loose, the ball has the speed of a tilt that has just sufficed;
- one that rocks in the pit it is in (`_rocks`: more than NEAR_MM off its place, and not PIT_MM from where it was PIT_S ago) is held as well, though it does not
  lie still: it is pushed in the same way, beside the feedback;
- while no camera frame shows it (BLIND_S) it is left alone wherever it is: a push would go on growing on a ball long loose.

**The way.** The ball is led along one way at a time: planned to a new target or past it (set_target, throw: control/pointplan.py), or a path to follow
(set_path, control/reference.py). Each says where the ball is to be, r(τ), with its speed ṙ and acceleration r̈: e = p − r(τ), and the velocity is relative
to ṙ. The feedforward is r̈ taken ahead by what each stage lags: a follows r̈(τ + lag), x1 r̈(τ + lag + 1/ω), u r̈(τ + lag + 2/ω) (lag: the drives',
s), so on the way δ1 = δ2 = 0 and the feedback has nothing to correct. At its end the ball rests on the target, a path's own end point.
A way to a point is there for the ball, not the other way round: its clock slows down for a ball that is BEHIND_MM[0] behind and stands at BEHIND_MM[1], so
one that friction held longer than planned is not chased after a point that is long gone, and goes past it. A path has times of its own. A ball that is
thrown leads its way itself, which ends where the law lets go of it. The next way goes on from where this one has got to, as fast as the ball kept up with
it; from the ball itself where it lies.

**Where the plate turns.** A ball rolling on a plate that pitches by θ about a point h below its top obeys (Lagrange, per
axis; s along the plate, r the ball's radius) (1+k)·s̈ = (h + (1+k)·r)·θ̈ + s·θ̇² − g·sin θ. So every tilt turns about the
point h = −(1+k)·r, i.e. (1+k)·r above the top (`pivot`, plate frame): the θ̈ term vanishes and the filter's input model
(gravity alone) holds, exactly so per axis (both tilted, Ry·Rx also twists the plate about its normal: second order). The
pivot costs a translation (I − R)·c: ~15 mm at 12°, ~30 mm at 23°.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, overload

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.linalg import solve_continuous_are

from control.ctlkernel import tilt_pose
from control.feasible import crank_limits
from control.kfkernel import OFF_MM
from control.pointplan import PointPlan, RunUp, onward, plan, throw
from control import balltests
from control.reference import Path, check, smoothed
from core.angle import DEG
from core.units import G_MM


REST_DEG = 0.02  # deg: a plate this near the tilt it goes to without a ball is there (`rests`)
ON_WAY_MM = 25.0  # mm: a ball this near the way's point follows it (a push takes it farther: the next way then starts from the ball)
BEHIND_MM = (5.0, 15.0)  # mm: how far behind its way a ball is when the way begins to wait, and when it stands
NEAR_OFF_MM = (
    7.0,
    12.0,
)  # mm rms over the last AHEAD_S: how far off its path a ball is when the feedback stops being gentle, and when it is firm
AHEAD_S = 3.0
NEAR_MM = 9.5  # mm: a ball that lies this near its target has arrived (a test asks for 10, control/balltests.py)
STOP_MM, STOP_V = 7.5, 50.0  # mm, mm/s: and so has one no faster than this whose drag will stop it this near
PUSH = 4000.0  # mm/s³: how fast the push on a ball that is held grows
PAST_MM = 25.0  # mm: how far past its place a ball may roll that the push has let go
PIT_MM, PIT_S = (
    5.0,
    0.25,
)  # mm, s: a ball that has not got this far in this time is in a pit (the unevenness of felt changes over 2.5 mm)
NO_PIT = (-math.inf, np.full(2, np.inf))  # (since when, about where: no ball watched yet)
BLIND_S = 0.1  # s: a ball that lay when it was last seen, longer ago than this, may have come loose since


@dataclass(frozen=True)
class ControlSpec:
    e: float = 2.7  # mm } Bryson weights: errors of equal cost
    v: float = 120.0  # mm/s
    u: float = 82.0  # mm/s² of tilt (≈ 0.8° for a solid ball)
    turn: float = 500.0  # mm/s³ of tilt, of the gentle feedback alone: how fast the plate turns
    calm: float = 19.0  # rad/s, the corner above which the feedback fades (the module docstring)
    level: float = 10.0  # deg/s, the rate back to rest without an estimate (no faster than the rate bound)
    target: tuple[float, float] = (0.0, 0.0)  # mm, where the ball should rest
    plan: float = 0.5  # of the cap: the acceleration the way to a new rest point asks of the ball (control/pointplan.py; 0: the target steps)
    plan_jerk: float = (
        0.4  # of the rate bound: the jerk (tilt rate) the way asks (0.4: docs/balance-limits.md, the plan_jerk sweep)
    )
    plan_v: float = 1000.0  # mm/s: the ball's speed on the way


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
    "turn",
    "calm",
    "level",
    "plan",
    "plan_jerk",
    "plan_v",
)  # what a trial may set (the cone is the plant's, target `at`)


KF_TUNABLE = (
    "accel",
    "uneven",
    "uneven_mm",
    "adapt_scale",
)  # and of the estimator's (control/estimator.py KFSpec): its noise model


def trial_overrides(text: str) -> dict[str, float]:
    """A trial's `ctl` ('k=v,…') as overrides of ControlSpec (TUNABLE) and KFSpec (KF_TUNABLE). ValueError: not one of those,
    or not a positive number (plan may be 0: off)."""
    out = overrides(text)
    for k, v in out.items():
        if k not in TUNABLE + KF_TUNABLE:
            raise ValueError(f"ctl {k!r}: one of {', '.join(TUNABLE + KF_TUNABLE)}")
        if not (math.isfinite(v) and (v > 0 or (v == 0 and k == "plan"))):
            raise ValueError(f"ctl {k}={v!r}: want a positive number")
        if k in ("plan", "plan_jerk") and not v <= 1:
            raise ValueError(f"ctl {k}={v!r}: a fraction of the plate's bound, at most 1")
    return out


def gains(spec: ControlSpec, omega: float, turn: float = math.inf) -> NDArray[np.float64]:
    """K (5,) of u = −b − K·[e, v, x0 + b, x1 + b, a + b] (the module docstring's plant at the shaper corner `omega`)."""
    c, w = spec.calm, omega
    A = np.array([[0, 1, 0, 0, 0], [0, 0, 0, 0, 1], [0, 0, -c, 0, 0], [0, 0, w, -w, 0], [0, 0, 0, w, -w]], float)
    B = np.array([[0], [0], [c], [0], [0.0]])
    Q = np.diag([1 / spec.e**2, 1 / spec.v**2, 0.0, 0.0, 0.0])
    Q[3:, 3:] += (w / turn) ** 2 * np.array([[1.0, -1.0], [-1.0, 1.0]])  # (δ̇2 = ω(δ1 − δ2))
    R = np.array([[1 / spec.u**2]])
    P = solve_continuous_are(A, B, Q, R)
    return (np.linalg.solve(R, B.T @ P))[0]


def _clip(v: NDArray[np.float64], cap: float) -> NDArray[np.float64]:
    """v shortened to |v| ≤ cap."""
    n = math.hypot(v[0], v[1])
    return v if n <= cap else v * (cap / n)


def _between(x: float, none: float, all_: float) -> float:
    """0 up to `none`, 1 from `all_` on, linear between."""
    return min(max((x - none) / (all_ - none), 0.0), 1.0)


def _goes(at: tuple[NDArray[np.float64], ...], pos: NDArray[np.float64]) -> float:
    """The share of its own speed that a way goes at while the ball at `pos` is behind its point `at` (r, ṙ, r̈)."""
    r, v, _ = at
    speed = math.hypot(v[0], v[1])
    return 1.0 - _between(float((r - pos) @ v) / speed, *BEHIND_MM) if speed > 1.0 else 1.0


def _kept_up(way: PointPlan | RunUp | Path, tau: float, pos: NDArray[np.float64]) -> tuple[NDArray[np.float64], ...]:
    """What the next way goes on from: the point that `way` has at `tau`, as fast as the ball at `pos` keeps up with it, or what a run-up leaves."""
    if isinstance(way, RunUp):
        return way.left(tau)
    at = way.at(tau)
    goes = _goes(at, pos)
    return at[0], goes * at[1], goes * goes * at[2]


class Balancer:
    """Policy for host/session/modes.py Balance: (t, estimate) -> pose offset [mm, deg]."""

    a: NDArray[np.float64]  # (2,) mm/s², the tilt streamed
    x1: NDArray[np.float64]  # (2,) mm/s², the shaper's first stage
    x0: NDArray[np.float64]  # (2,) mm/s², the feedback's own stage before it
    w: NDArray[np.float64]  # (2,) mm/s³, ȧ over the last step
    t: float | None

    omega: float  # rad/s, the shaper's corner (two stages: ~2/ω of lag), once shaped
    w_cap: float  # mm/s³, the tilt's rate bound r valid in the whole cone, once shaped (bound: it is higher nearer level, `rate_at`)

    def __init__(self, k: float, pivot_mm: ArrayLike, cone: float, spec: ControlSpec = ControlSpec(), lag: float = 0.0):
        """`cone`: the tilt (deg) the plant certifies reachable about the pivot (plant/plant.py tilt_cap); `lag`: the drives' (s),
        which a path's feedforward leads by. It runs once bound (or shaped). The ball's own pull turns at |v|/radius with the radius the estimate
        was read at (`est["radius"]`, control/estimator.py `state`): the law has no ball of its own to take one from."""
        if not (math.isfinite(cone) and 0 < cone < 90):
            raise ValueError(f"cone {cone!r}: a tilt in (0, 90) deg")
        self.k, self.spec, self.lag, self.cone = k, spec, float(lag), float(cone)
        self.calm = float(spec.calm)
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
        self.K, self.K_gentle = gains(self.spec, self.omega), gains(self.spec, self.omega, self.spec.turn)
        self.along: tuple[Path, Path] | None = None  # a path and the way led along it (`_way_along`)

    @overload
    def rate_at(self, a_norm: float, h: float) -> float: ...
    @overload
    def rate_at(self, a_norm: NDArray[np.float64], h: float) -> NDArray[np.float64]: ...
    def rate_at(self, a_norm: float | NDArray[np.float64], h: float) -> float | NDArray[np.float64]:
        """mm/s³: the rate bound for a step of h s from |a| = a_norm (bound: the crank's there, control/feasible.py; shaped: w_cap)."""
        return self.w_cap if self.limits is None else self.limits.rate_at(a_norm, h)

    @property
    def _late(self) -> float:
        """s: how long after the feedback asks for it the plate has the tilt."""
        return self.lag + 2 / self.omega + 1 / self.spec.calm

    @property
    def dw(self) -> float:
        """mm/s⁴: what |Δȧ/Δt| stays within on regular ticks (the module docstring)."""
        return 2 * self.omega * self.w_cap

    def bound(self, ik, base, budget: float, v_max: float) -> None:
        """Shape the law on the crank of the host's IK `ik` about pose `base` (control/feasible.py crank_limits: within `budget`
        deg/s², the host's plan room host/safety/accel.py A_PLAN, and v_max deg/s, host/rules/dynamics.py balance_speed_max) on regular ticks:
        r is the crank's speed, and ω what the acceleration then leaves. Every Balance the host runs is bound; ValueError where the cone cannot be held."""
        limits = crank_limits(ik, base, self.c, self.k, self.cone, budget, v_max)
        self.shape(limits.omega, limits.w_cap)
        self.limits = limits

    def set_target(self, xy: ArrayLike) -> None:
        """Rest the ball at `xy` (mm, plate) from the next tick, instead of the path being followed: the way there goes on from the path's."""
        r = np.asarray(xy, float)
        if r.shape != (2,) or not np.isfinite(r).all():
            raise ValueError(f"target {xy!r}: two finite mm")
        self.r, self.way_due, self.thrown = r, True, None

    def throw(self, xy: ArrayLike, v: ArrayLike) -> None:
        """From the next tick take the ball, at rest, through `xy` (mm, plate) at the velocity `v` (mm/s), and let go of it there as it has that speed
        (control/pointplan.py RunUp; `thrown_at`: when it did): from then on it is to rest at `xy`, and the feedback alone stops it, as after a flick
        (mode H of the ball tests, control/balltests.py). A ball that does not get there in time is not thrown: every bound of the law holds on the way."""
        vel = np.asarray(v, float)
        if vel.shape != (2,) or not np.isfinite(vel).all() or not vel.any():
            raise ValueError(f"throw {v!r}: two finite mm/s, not both 0")
        self.set_target(xy)
        self.thrown, self.thrown_at = vel, None

    def check_path(self, path: Path, reach: float) -> None:
        """Infeasible (control/reference.py check), with the numbers, where `path` leaves `reach` mm or needs more tilt than the cone. Works out
        the way `set_path` will lead along too. Up to a second: before the run, not in a tick."""
        check(path, self.a_cap, reach)
        self._way_along(path)

    def _way_along(self, path: Path) -> Path:
        """The way the ball is led to follow `path`: `path` itself, or, where the tilt rate it asks passes the law's (`rate_at` where the plate is), its
        average just wide enough to keep within it (control/reference.py `smoothed`), no point of it further from `path` than the largest distance a
        followed path may be off it by (`balltests.OFF_MM`). Kept for the path last asked for, until the law is
        shaped anew."""
        if self.K is None:
            return path
        if self.along is None or self.along[0] is not path:
            way = smoothed(path, lambda a: self.rate_at(a, 0.0), balltests.OFF_MM[1])
            self.along = (path, way)
        return self.along[1]

    def set_path(self, path: Path, t0: float) -> None:
        """Follow `path`, one that `check_path` let pass, from host time t0 on (at rest where it starts until then), then rest the ball where it ends.
        The way led may be its average (`_way_along`): the path itself is still the order (`path`, `goal`), and the judge reads it."""
        self.r = path.at(path.duration)[0]
        self.asked = path
        self.way = self._way_along(path)
        self.way_t0, self.way_due = float(t0), False
        self.off2 = NEAR_OFF_MM[1] ** 2  # mm²: how far off its path the ball has been lately (`_gain`)
        self.walked = self.thrown = None

    @property
    def path(self) -> Path | None:
        """The path being followed: an order, as the target is, where a way to the target is only how the law goes there. The path as asked, where the
        way led is its average."""
        return self.asked if isinstance(self.way, Path) and not self.way_due else None

    def goal(self, t: float) -> np.ndarray:
        """Where the ball should be at host time t (mm, plate): the followed path's point, else the target."""
        return self.r if self.path is None else self.path.at(t - self.way_t0)[0]

    def reset(self, t: float | None = None) -> None:
        """Level and at rest, its clock at t (None: from its next call)."""
        self.x0, self.x1, self.a, self.w = np.zeros(2), np.zeros(2), np.zeros(2), np.zeros(2)
        self.t = t
        self.h_prev = 0.0  # s, the step before (0: none, the first step does not move)
        self.way: PointPlan | RunUp | Path | None = None  # what the ball is led along, from way_t0
        self.way_t0, self.way_due = 0.0, True  # (due: planned at the next tick, _way)
        self.walked: PointPlan | Path | None = None  # the last to end, until the next, a ball lost or a reset
        self.asked: Path | None = None  # the path as asked, where the way led may be its average (`path`, `goal`)
        self.thrown = None  # mm/s: the next way is to go past the target at this velocity (`throw`)
        self.thrown_at: float | None = None  # host s it let go of the ball last told to be thrown (None: it has not)
        self.held = False  # the ball lay a tick ago
        self.push = 0.0  # mm/s², on a ball that friction holds where it is not to be, besides the feedback's
        self.pit = NO_PIT  # (since when, about where) the ball has not got PIT_MM away

    def warm(self) -> None:
        """The kernel loaded now (numba: milliseconds, once a process), not on the first tick of the balancing."""
        tilt_pose(0.0, 0.0, float(self.k), self.cone, self.c, np.empty(6))

    def _rest(self, est: dict) -> NDArray[np.float64]:
        """The tilt of a plate with no ball to balance: the one that holds a ball still by the `level` in `est` (inside the cap's disk)."""
        return _clip(-est["level"], self.a_cap)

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
        if isinstance(self.way, RunUp) and self.way.lead(est["pos"], est["vel"], t - self.way_t0):
            self.way, self.thrown_at = None, t
        if self.way is not None and t - self.way_t0 > self.way.duration:
            self.way, self.walked = None, None if isinstance(self.way, RunUp) else self.way

    def _planned(self, t: float, est: dict) -> None:
        """A way to rest at the target, where `plan` asks for it (0: none, the target steps): on from the way being walked or the end of the one walked
        last (the plate may still lean to stop the ball there), or from where the ball is now when there is none, the ball is more than ON_WAY_MM off it or
        lies and is not being led nearer to the target, or `onward` finds none that stays on the plate."""
        if self.spec.plan <= 0:
            self.way = None
            return
        a_max, j_max = self.spec.plan * self.a_cap, self.spec.plan_jerk * self.w_cap
        tau, on = t - self.way_t0, self.way or self.walked
        if on is not None and math.dist(est["pos"], on.at(tau)[0]) > ON_WAY_MM:
            on = None
        # (the same target told again: the way to it goes on, unless it is a throw's, which would not stop there)
        if on is None or on.thrown or on.target is None or not np.array_equal(on.target, self.r):
            at = self._goes_on(on, tau, est)
            onto = None if at is None else onward(at, self.r, a_max, j_max, self.spec.plan_v)
            self.way = onto or plan(est["pos"], est["vel"], self.r, a_max, j_max, self.spec.plan_v)
            self.way_t0, self.walked = t, None

    def _goes_on(
        self, on: PointPlan | RunUp | Path | None, tau: float, est: dict
    ) -> tuple[NDArray[np.float64], ...] | None:
        """What a new way goes on from: the way `on` at `tau` (`_kept_up`). None, from where the ball is now: there is no such way, or the ball lies and is
        not being led nearer to the target (by a run-up it never is: that is where the ball itself was a tick ago)."""
        at = None if on is None else _kept_up(on, tau, est["pos"])
        led = on is self.way and not isinstance(on, RunUp)
        nearer = at is not None and led and math.dist(at[0], self.r) < math.dist(est["pos"], self.r)
        if est["lies"] and not nearer:
            at, self.push = None, 0.0  # (what leads and pushes it does so toward another place)
        return at

    def _led(self, t: float, dt: float, est: dict) -> tuple[NDArray[np.float64], ...]:
        """Where the ball is to be now, how fast, and the feedforward of each stage (the module docstring): on the way, its clock held back by as much as the
        ball is behind it; else the target, at rest."""
        way, none = self.way, np.zeros(2)
        if way is None:
            return self.r, none, none, none, none
        goes = 1.0
        if not way.thrown and not isinstance(way, Path):
            goes = _goes(way.at(t - self.way_t0), est["pos"])
            self.way_t0 += dt * (1.0 - goes)
        tau = t - self.way_t0
        r, rd, _ = way.at(tau)
        return r, goes * rd, *(goes * goes * way.at(tau + self.lag + n / self.omega)[2] for n in range(3))

    def _stays(self, e: NDArray[np.float64], est: dict) -> bool:
        """Whether a ball `e` off its target, on no way, is where its friction may have it (the module docstring). What rolls goes on at its speed while the
        plate still turns, then its drag stops it."""
        if not est["holds"]:
            return False
        if est["lies"]:
            return math.hypot(e[0], e[1]) <= NEAR_MM
        v = est["vel"]
        speed = math.hypot(v[0], v[1])
        e = e + v * (self._late - 1 / self.omega + speed / (2 * max(est["drag"], 1.0)))
        return speed < STOP_V and math.hypot(e[0], e[1]) <= STOP_MM

    def _past(self, a: float, late: float) -> float:
        """mm a ball rolls that comes loose under a net pull a: the camera sees that it has once it is OFF_MM off its place, and `late` s after that the plate
        begins to take the pull back, at its rate bound."""
        late += math.sqrt(2 * OFF_MM / a)
        w, v = self.w_cap, a * late
        s = (a + math.sqrt(a * a + 2 * w * v)) / w  # s more, until it stands
        return v * late / 2 + (v + (a / 2 - w * s / 6) * s) * s

    def most(self, d: float, age: float, est: dict[str, Any]) -> float:
        """mm/s²: the hardest push toward its place on a ball that lies `d` mm off it, last seen `age` s ago: under more it would go farther than PAST_MM past."""
        late, lo, hi = age + self.lag + 2 / self.omega, 0.0, self.a_cap
        for _ in range(12):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if self._past(mid, late) < d + PAST_MM else (lo, mid)
        return est["drag"] + lo

    def _want(self, t: float, dt: float, est: dict) -> np.ndarray:
        """The tilt the law wants from an estimate (inside the cap's disk): the feedback, through its stage x0, and the feedforward."""
        self._way(t, est)
        r, rd, f0, f1, f2 = self._led(t, dt, est)
        e, b = est["pos"] - r, self._bias(est)
        K = self._gain(e, dt)
        held, age = est["lies"], max(t - est["seen"], 0.0)
        if (self.way is None and self._stays(e, est)) or (held and age > BLIND_S):
            self.push = 0.0
            still = -(est["pull"] + est["heavy"][:2])
            return _clip(self._calmed(_clip(still, self.a_cap), held, dt), self.a_cap)
        x = (self.x0 + b, self.x1 + b - f1, self.a + b - f0)
        u = f2 - b - (K[0] * e + K[1] * (est["vel"] - rd) + K[2] * x[0] + K[3] * x[1] + K[4] * x[2])
        d = math.hypot(e[0], e[1])
        rocks = self._rocks(t, est["pos"], d, held)
        if not held:  # (what rolls or rocks stays with the feedback's own stage; a push goes past it, and is gone at once with the pit)
            u = f2 + self._calmed(_clip(u, self.a_cap) - f2, held, dt)
        if (held or rocks) and d > 0 and not (self.way is not None and self.way.thrown):
            u = self._pushed(u, e, d, dt, est, age)
        else:
            self.push = 0.0
        if held:
            u = f2 + self._calmed(_clip(u, self.a_cap) - f2, held, dt)
        return _clip(u, self.a_cap)

    def _pushed(self, u: np.ndarray, e: np.ndarray, d: float, dt: float, est: dict, age: float) -> np.ndarray:
        """u with the push that grows on a ball that does not come, `d` mm behind (its error e), up to what the plate can take back once it is loose."""
        # (a way waits for the ball: this is as far as it has to go, not as far as it is behind)
        far = d if isinstance(self.way, Path) else math.dist(est["pos"], self.r)
        most, push = self.most(far, age, est), self.push + PUSH * _between(d, *BEHIND_MM) * dt
        net = u - push * e / d + est["level"]
        if math.hypot(net[0], net[1]) <= most:
            self.push = push
        return _clip(net, most) - est["level"]

    def _rocks(self, t: float, pos: NDArray[np.float64], off: float, lies: bool) -> bool:
        """Whether the ball at `pos`, `off` mm from where it is to be, moves and has not got out of the place it is in (from when it last lay on: one just loose is on its way)."""
        since, about = self.pit
        if lies or math.dist(pos, about) > PIT_MM:
            self.pit = since, about = t, pos.copy()
        return off > NEAR_MM and t - since > PIT_S

    def _calmed(self, u: NDArray[np.float64], held: bool, dt: float) -> NDArray[np.float64]:
        """x0, a step of dt s toward the feedback u. All the way for a ball that is held, whose place does not move the plate, and when it comes loose: the
        push that freed it is taken back at once."""
        at_once, self.held = held or self.held, held
        self.x0 = self.x0 + (1.0 if at_once else 1.0 - math.exp(-self.spec.calm * dt)) * (u - self.x0)
        return self.x0

    def _gain(self, e: NDArray[np.float64], dt: float) -> NDArray[np.float64]:
        """K, as gentle on a ball that follows a path as `e` (mm off it) has left room for."""
        assert self.K is not None  # (shaped: __call__)
        if not isinstance(self.way, Path):
            return self.K
        self.off2 += (1.0 - math.exp(-dt / AHEAD_S)) * (float(e @ e) - self.off2)
        return self.K_gentle + _between(math.sqrt(self.off2), *NEAR_OFF_MM) * (self.K - self.K_gentle)

    def _bias(self, est: dict) -> NDArray[np.float64]:
        """b: what will pull the ball beside the tilt when the plate gets to answer (mm/s²; the module docstring)."""
        far = est["fades"] * self._late
        b = est["bias"] - (1 - (1 + far) * math.exp(-far)) * (est["pull"] - est["level"])
        heavy = est["heavy"]
        if np.any(heavy):
            tx, ty = np.array([-est["vel"][1], est["vel"][0]]) / est["radius"] * self._late
            phi = math.hypot(tx, ty)
            if phi > 0.0:
                ux, uy, uz = ty * heavy[2], -tx * heavy[2], tx * heavy[1] - ty * heavy[0]
                turned = (
                    heavy[:2]
                    + (math.sin(phi) / phi) * np.array([ux, uy])
                    + ((1 - math.cos(phi)) / phi**2) * np.array([ty * uz, -tx * uz])
                )
                b = b - heavy[:2] + turned
        return b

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
        u, rate = (self._want(t, dt, est), r) if est["ok"] else (self._rest(est), min(self.w_level, r))
        step = 1.0 - math.exp(-self.omega * h)  # the exact held-input step (the docstring's shaper)
        self.x1 = self.x1 + _clip(step * (u - self.x1), rate * min(h, self.h_prev))
        self.x1 = self.a + _clip(
            self.x1 - self.a, r / self.omega
        )  # (|ȧ| = ω·|x1 − a| ≤ r where r has come down: farther out)
        a = self.a + step * (self.x1 - self.a)
        if dt > 0:
            self.w, self.h_prev = (a - self.a) / dt, h
        self.a = a
        if not est["ok"]:
            # (a ball found: the feedback goes on from the tilt the plate has, and nothing has been pushed yet)
            self.x0, self.push, self.pit = a, 0.0, NO_PIT
        pose = np.empty(6)
        tilt_pose(a[0], a[1], float(self.k), self.cone, self.c, pose)
        return pose
