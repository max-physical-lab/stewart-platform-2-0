"""The crank acceleration a real run is held to (deg/s²): ONE rule (`A_LIM`, `within`) and every reading of it — the admission
checks (min-jerk, cosine, sampled paths), the certification of a pose path at the host tick, the runtime guard (AccelGuard) and the
stream filter's trim (CrankCap). Above the cap a path is refused or the host stops; nothing is smoothed.

The cap protects the transmission: the crank clamp slips stochastically from 6,000 deg/s² (camera-judged; the encoder sits upstream
of the belt and cannot see a slip), 5,000 ran clean, and the user's cap sits at the clean level. The motor's own bound is far above it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Protocol

import numpy as np
from numpy.typing import ArrayLike, NDArray

A_MOTOR_BOUND = 86650.0  # deg/s²: the motor's bound (0.8·amax/N, the drive model's row 6)
A_CLEAN_OBS = 5000.0  # deg/s²: the largest camera-checked clean level
A_SLIP_OBS = 6000.0  # deg/s²: the lowest observed slip (stochastic). Camera-judged z pulses (V 150 deg/s, 10 cosines per turn, visual home after
# each): 3,000, 4,500 and 5,000 clean (<= 0.21 deg); 6,000 slipped leg 0 by 36.2 deg and leg 1 by 2.6 deg; 6,500 leg 3 slipped every turn;
# 9,500 leg 0 by 17.65 deg; a 20k step leg 0 by 29.5 deg. The threshold is random (leg 0 survived 9.5k and slipped at 6k): friction clamping,
# not a fixed strength; the weak legs are 0, 3, 1. Encoder-only readings (9,719 'safe') see no belt slip and are not evidence. The motor's own
# bound (86,650) lies above it.
A_LIM = min(A_MOTOR_BOUND, A_CLEAN_OBS)  # deg/s²: the user's cap, at the clean level, under the lowest slip
A_LIM_NOTE = "transmission slips from 6,000 deg/s² (camera, 2026-11-29); clean at 5,000; user cap 5,000"
A_TRIM = math.degrees(
    1.0
)  # deg/s² (1 rad/s²): the cap's share the host's trim ramp holds (host/rules/level.py RAMP_ACC); the guard reads plan + trim
A_PLAN = (
    A_LIM - A_TRIM
)  # deg/s²: the room every plan, admission and certification is held to (4,943); a plan at it under a ramping trim stays
# 11-30: a move planned at the full A_LIM under a Vision Follow trim read 5,057 deg/s² and the host stopped; hence this split.
# within A_LIM (the trim adds to the plan's own acceleration at the guard, so the plan keeps this much room)
# deg/s (74.3): the fastest the daemon lets a balance turn a crank (rtcore tag_grid.rs V_G). A crank 2° on in the longest frame, 25 ms, is a jump to the
# daemon's guard (JUMP_PER_TICK_RAD, FILTER_DT_MAX_S), and the trim and the source switch may turn it at 0.05 rad/s each (RAMP) on top of the balance.
V_BALANCE = 2.0 / 0.025 - 2 * math.degrees(0.05)
MIN_JERK_PEAK = (
    10 / 3**0.5
)  # |u''| max over τ ∈ [0, 1] of the min-jerk profile u = 10τ³ − 15τ⁴ + 6τ⁵ (at τ = ½ ± 1/(2√3))
CAP_ITERS = 20  # CrankCap's bisection steps on λ (lo is always the feasible end: fewer steps only leave 2⁻²⁰ of the change unused)


class Reach(Protocol):
    """The crank IK's reach (kin/crank.py CrankIK.reach): the crank angles (rad) of a pose on the branch `prev` keeps, and per leg
    whether it closes."""

    def __call__(
        self, pose: NDArray[np.float64], prev: NDArray[np.float64] | None = None
    ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]: ...


class Reacher(Protocol):
    """An object with the crank IK's reach (kin/crank.py CrankIK): the paths are walked through it."""

    reach: Reach


class Plan(Protocol):
    """A plan the host commands (host/rules/plan.py): its duration T (s) and its pose at time t (s)."""

    @property
    def T(self) -> float: ...

    def __call__(self, t: float) -> NDArray[np.float64]: ...


def within(acc: float) -> bool:
    """True when an acceleration (deg/s²) is at most the cap (the runtime guard's reading: plan + trim; 1e-9 relative)."""
    return acc <= A_LIM * (1 + 1e-9)


def plannable(acc: float) -> bool:
    """True when a planned acceleration (deg/s²) leaves the trim its share: at most A_PLAN (1e-9 relative: a plan made at it runs)."""
    return acc <= A_PLAN * (1 + 1e-9)


def cosine_peak_accel(far: float, dur: float, cycles: float) -> float:
    """The peak acceleration (deg/s²) of a cosine move θ = far/2·(1 − cos(2π·cycles·t/dur)): cycles ½ (an arrive), 1 (a roundtrip)."""
    return far / 2 * (2 * math.pi * cycles / dur) ** 2


def peak_accel(theta_deg: ArrayLike, dt: float, rest: bool = True) -> tuple[float, int, int]:
    """(largest |a| deg/s², its sample k, its leg) of a uniformly sampled crank path (K×6 deg, spacing dt): the second difference, a[k]
    the change of velocity at sample k. rest: the path starts and ends at rest (a zero velocity before the first and after the last)."""
    th = np.asarray(theta_deg, float)
    v = np.diff(th, axis=0) / dt
    if rest:
        v = np.vstack([np.zeros((1, th.shape[1])), v, np.zeros((1, th.shape[1]))])
    a = np.abs(np.diff(v, axis=0)) / dt
    k, leg = np.unravel_index(int(np.argmax(a)), a.shape)
    return float(a[k, leg]), int(k) + (0 if rest else 1), int(leg)


def crank_path(ik: Reacher, poses: Iterable[ArrayLike], rate: float) -> NDArray[np.float64]:
    """K×6 crank angles (deg) of a pose path sampled at the tick (rate, Hz), through the IK in its own branch (prev keeps it continuous).
    ValueError naming the sample where a leg cannot close."""
    prev: NDArray[np.float64] | None = None
    out: list[NDArray[np.float64]] = []
    for k, pose in enumerate(poses):
        q, ok = ik.reach(np.asarray(pose, float), prev=prev)
        if not ok.all():
            raise ValueError(
                f"the path leaves the crank's reach at t = {k / rate:.4f} s (leg {int(np.flatnonzero(~ok)[0])})"
            )
        out.append(np.degrees(q))
        prev = q
    return np.array(out)


def ticks(plan: Plan, rate: float) -> list[NDArray[np.float64]]:
    """The poses the host commands of a plan, one a tick (rate, Hz) from its start through the first tick at or past its end (where the
    runtime's tick asks it): a move shorter than its last tick is not read as stopping in one tick."""
    return [plan(i / rate) for i in range(int(math.ceil(plan.T * rate)) + 1)]


def check_poses(rig: dict[str, object], poses: Iterable[ArrayLike], rate: float, what: str) -> None:
    """ValueError unless the pose path's crank (through the IK of `rig`, at the tick) is within the cap (the certification's use)."""
    from kin.crank import CrankIK  # the certify worker and the way home, not the runtime guard  # lazy: defers numba

    refuse_if_over(crank_path(CrankIK(rig), poses, rate), 1 / rate, what)


def refuse_if_over(theta_deg: ArrayLike, dt: float, what: str) -> None:
    """ValueError when the path's crank acceleration is over a plan's room (A_PLAN): names the time, the leg and the value."""
    acc, k, leg = peak_accel(theta_deg, dt)
    if not plannable(acc):
        raise ValueError(
            f"{what}: crank acceleration {acc:,.0f} deg/s² at t = {k * dt:.4f} s (leg {leg}) > {A_PLAN:,.0f} deg/s² "
            f"(the cap {A_LIM:,.0f} less the trim's {A_TRIM:.0f}; {A_LIM_NOTE}): refused, not smoothed"
        )


def guard_reading(
    dq: NDArray[np.float64], dt: float, v_prev: NDArray[np.float64], dt_prev: float
) -> NDArray[np.float64]:
    """|Δv|/Δt per leg of a step dq over dt after a velocity v_prev over dt_prev: Δt = (dt + dt_prev)/2 (each velocity is the slope at
    its interval's middle), the second divided difference. With dt alone, a tick late by a period read a path 1.5× too fast."""
    return np.abs(dq / dt - v_prev) / ((dt + dt_prev) / 2)


def guard_readings(t: ArrayLike, q_rad: ArrayLike) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """A recorded commanded crank path (t s, q rad per tick, (n, 6)) read as AccelGuard reads it, tick by tick from the first: (|velocity|
    per step (n−1, 6) deg/s, the guard's reading per tick from the third (n−2, 6) deg/s², `guard_reading` on uneven ticks). The evals'
    measure of a mode's command (evals/scenarios.py metrics). On the simulated clock's ticks: a real run's jittered ticks read its
    steps over other Δt, and its guard starts over at a rebase or drive-off (host/served/rtrun.py), which a recording does not."""
    t, q = np.asarray(t, float), np.degrees(np.asarray(q_rad, float))
    if len(t) < 3:
        raise ValueError(f"guard_readings: {len(t)} ticks, the guard's first reading needs 3")
    dt = np.diff(t)
    v = np.diff(q, axis=0) / dt[:, None]
    a = np.abs(v[1:] - v[:-1]) / ((dt[1:] + dt[:-1]) / 2)[:, None]
    return np.abs(v), a


class GuardTrip(RuntimeError):
    """A runtime guard's trip (this cap, or the relabel check of host/safety/lastpose.py): the drives are told stop and the session faults, the hub serves on
    (the live trip is the daemon's, seen as telemetry in host/served/rtrun.py `on_telemetry`; the user 2026-12-07). Not the host's death: that is any other exception of the tick (`_died`)."""


class AccelGuard:
    """The host's copy of the daemon's runtime detector (rtcore sp2-core safety/accel.rs `AccelGuard`, read the same way): the commanded crank of each tick. The first two commanded ticks after the drives come on set the
    velocity reference (the enable gap is a position step, bounded by the tick's jump check); from the third the guard reading is held
    to the cap. `push` raises GuardTrip past it: the drives are stopped, the trip logged and shown, the host lives."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.n: int = 0
        self.prev_t: float = 0.0
        self.prev_q: NDArray[np.float64] = np.zeros(6)
        self.prev_v: NDArray[np.float64] = np.zeros(6)
        self.prev_dt: float = 0.0
        self.a: NDArray[np.float64] | None = (
            None  # the last push's reading per leg (deg/s²; None: no reading yet), with its step:
        )
        self.dq: NDArray[np.float64] = np.zeros(6)  # (deg) over dt after dt_prev (s): the step behind the last reading
        self.dt = self.dt_prev = 0.0

    def push(self, t: float, q_rad: ArrayLike) -> None:
        q = np.degrees(np.asarray(q_rad, float))
        self.a = None
        if self.n >= 1 and t > self.prev_t:
            dt = t - self.prev_t
            if self.n >= 2:
                a = self.a = guard_reading(q - self.prev_q, dt, self.prev_v, self.prev_dt)
                self.dq, self.dt, self.dt_prev = q - self.prev_q, dt, self.prev_dt
                leg = int(np.argmax(a))
                if not within(float(a[leg])):
                    raise GuardTrip(
                        f"the commanded crank accelerates {a[leg]:,.0f} deg/s² (leg {leg}, t = {t:.4f} s) > {A_LIM:,.0f} deg/s² ({A_LIM_NOTE}): stopped"
                    )
            self.prev_v, self.prev_dt = (q - self.prev_q) / dt, dt
        self.n += 1
        self.prev_t, self.prev_q = t, q


class CrankCap:
    """The stream filter's step, read the guard's way and trimmed within the cap. The filter's kernel holds |J·a| to the cap at
    the J of its last budget refresh; the guard reads the commanded crank itself (q̈ = J·a + vᵀHv, up to 3.9 % over at the filter's
    speed ceiling). Where a step is over, its change of velocity is scaled back (v_prev + λ·(v − v_prev), λ ∈ [0, 1]) until it
    is within: exact by construction. λ = 0 keeps the velocity; a step over even then is taken and the guard decides.
    reach(pose, prev) -> (q rad, ok): the platform's IK (kin.crank.CrankIK.reach); cap: rad/s² (Budget.a_crank); rate: the tick (Hz)."""

    def __init__(
        self, reach: Reach, cap: float, rate: float
    ):  # cap: a plan's room (A_PLAN in rad/s², by Budget.a_crank)
        self.reach, self.cap, self.h = reach, float(cap), 1 / float(rate)
        self.q: NDArray[np.float64] | None = None  # the crank at the filter's pose
        self.qv: NDArray[np.float64] = np.zeros(6)  # the crank's velocity over the last step (rad/s)
        self.dt = 0.0  # that step's dt

    def reset(self, x: ArrayLike, v: ArrayLike) -> None:
        """Taken over at pose x with pose velocity v: the crank there, and its velocity as the last tick's step would have made it."""
        h = self.h
        q, ok = self.reach(np.asarray(x, float), None)
        self.q = q if ok.all() else None
        self.qv, self.dt = np.zeros(6), h  # at rest the tick before (the host held it), as the guard read it
        if self.q is not None and np.any(v):
            back, ok = self.reach(np.asarray(x, float) - np.asarray(v, float) * h, self.q)
            if ok.all():
                self.qv, self.dt = (self.q - back) / h, h

    def _acc(self, q1: NDArray[np.float64], dt: float) -> float:
        assert self.q is not None
        return 0.0 if self.dt <= 0 else float(guard_reading(q1 - self.q, dt, self.qv, self.dt).max())

    def fit(
        self,
        x0: NDArray[np.float64],
        v0: NDArray[np.float64],
        x1: NDArray[np.float64],
        v1: NDArray[np.float64],
        dt: float,
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """The kernel's step x0, v0 -> x1, v1 over dt, within the cap as the guard reads it (x, v)."""
        if dt <= 0 or self.q is None:
            return x1, v1
        q1, ok = self.reach(x1, self.q)
        if ok.all() and self._acc(q1, dt) > self.cap:
            lo, hi = 0.0, 1.0
            for _ in range(CAP_ITERS):
                lam = (lo + hi) / 2
                q, ok = self.reach(x0 + (v0 + lam * (v1 - v0)) * dt, self.q)
                if ok.all() and self._acc(q, dt) <= self.cap:
                    lo = lam
                else:
                    hi = lam
            v1 = v0 + lo * (v1 - v0)
            x1 = x0 + v1 * dt
            q1, ok = self.reach(x1, self.q)
        if ok.all():
            self.qv, self.dt, self.q = (q1 - self.q) / dt, dt, q1
        return x1, v1
