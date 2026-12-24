"""The review's bench: the repo's simulated balance (host/session/simtrial.py Trial, as evals/scenarios.py run builds it) under the pattern
"target out, back OUT s later, every EVERY s", with one part of the path changed at a time.

A CONTACT is the ball's centre at EDGE_MM or more from the middle (the plant's truth, every 5 ms): the plant has no rail (its plate ends at 140 mm),
so the bench counts the touch and, unless `rail` is asked for, lets the ball go on.

`plan()` is replaced here, in this process only: both axes get a_max/sqrt2, j_max/sqrt2 and v_max/sqrt2 (`way="fair"`), so that the known fault of
its direction share does not hide the others. `way="shares"` is the branch's own.

    PYTHONPATH=. uv run python review-scripts/rvbench.py --help
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

import control.balancer as balancer
import control.pointplan as pointplan
from control.balancer import Balancer, ControlSpec
from control.estimator import KFSpec
from core import procpool
from evals.perturb import tilt_cap
from host.session.modes import Balance
from host.session.simtrial import WARMUP, Trial, lag
from hw.ball import BALLS
from hw.camera import CameraSpec
from plant.ballbody import pivot
from plant.plant import Plant

EDGE_MM = 125.0
OUT_S, EVERY_S, START_S = 1.2, 5.0, 1.0
RADII = (40.0, 60.0, 80.0, 100.0)
GOLDEN = 137.508

_plan_own = pointplan.plan
plans = {"n": 0, "none": 0}


def plan_fair(pos, vel, acc, target, a_max, j_max, v_max):
    """control/pointplan.py plan with both axes at 1/sqrt2 of every bound: `share` as the function itself has it for a way of no length."""
    from ruckig import InputParameter, Result, Ruckig, RuckigError, Synchronization, Trajectory

    s = 1 / math.sqrt(2)
    inp = InputParameter(2)
    inp.current_position, inp.current_velocity, inp.current_acceleration = [*map(float, pos)], [*map(float, vel)], [*map(float, acc)]
    inp.target_position, inp.target_velocity, inp.target_acceleration = [*map(float, target)], [0.0, 0.0], [0.0, 0.0]
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = [v_max * s] * 2, [a_max * s] * 2, [j_max * s] * 2
    inp.synchronization = Synchronization.Phase
    traj = Trajectory(2)
    plans["n"] += 1
    try:
        ok = Ruckig(2).calculate(inp, traj) in (Result.Working, Result.Finished)
    except (RuckigError, ValueError):
        ok = False
    if not ok:
        plans["none"] += 1
        return None
    return pointplan.PointPlan(traj)


class Line:
    """A one-dimensional way along the segment from the ball to the target, read as control/pointplan.py PointPlan is."""

    def __init__(self, traj, p0, d):
        self.traj, self.p0, self.d, self.duration = traj, p0, d, float(traj.duration)

    def at(self, t: float):
        p, v, a = self.traj.at_time(min(max(t, 0.0), self.duration))
        return self.p0 + p[0] * self.d, v[0] * self.d, a[0] * self.d


def plan_line(pos, vel, acc, target, a_max, j_max, v_max):
    """The fix issue 1911 names, as its text says it: the straight segment from the ball to the target, in one dimension with the whole limits;
    of the start's speed and acceleration only what points at the target (the rest is the feedback's)."""
    from ruckig import InputParameter, Result, Ruckig, RuckigError, Trajectory

    pos, target = np.asarray(pos, float), np.asarray(target, float)
    n = float(np.hypot(*(target - pos)))
    d = (target - pos) / n if n > 1e-9 else np.array([1.0, 0.0])
    inp = InputParameter(1)
    inp.current_position, inp.current_velocity, inp.current_acceleration = [0.0], [max(0.0, float(vel @ d))], [max(0.0, float(acc @ d))]
    inp.target_position, inp.target_velocity, inp.target_acceleration = [n], [0.0], [0.0]
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = [v_max], [a_max], [j_max]
    traj = Trajectory(1)
    plans["n"] += 1
    try:
        ok = Ruckig(1).calculate(inp, traj) in (Result.Working, Result.Finished)
    except (RuckigError, ValueError):
        ok = False
    if not ok:
        plans["none"] += 1
        return None
    return Line(traj, pos.copy(), d)


@dataclass(frozen=True)
class Variant:
    """One bench setting; every field but the one under test stays at its default."""

    way: str = "fair"  # fair | shares (the branch's own) | line (issue 1911's fix as its text says it) | none (the target steps: spec.plan 0)
    ctl: dict = field(default_factory=dict)  # ControlSpec overrides
    kf: dict = field(default_factory=dict)  # KFSpec overrides
    est: str = "kf"  # kf | truth (the plant's position and velocity, the filter's bias) | truth0 (the same, bias 0)
    bias: str = "kf"  # kf | zero (the law reads 0) | cap:<mm/s2> (its norm cut)
    cap: float = 1.0  # × the certified cone
    rate: float = 1.0  # × the tilt-rate bound
    drop: int = 0  # every drop-th camera frame is missing
    dup: bool = False  # every frame comes twice
    late: str = ""  # "<n>:<ms>": every n-th frame reaches the host <ms> later
    hide: str = ""  # "<s>:<s>": from the first time after each move's start the ball goes unseen for the second (frames come, none shows it)
    rail: bool = False  # a rail at EDGE_MM (a spring and damper on the ball's centre)
    # the daemon between host and plate: "" none | "engine" (rtcore's own, review-scripts/rtbridge) | "engine:<path>" (another build of it) |
    # "filter:<rad/s>:<deg/s2>" (its pose filter's two numbers alone, rtbridge.Follower)
    rt: str = ""
    hz: int = 0  # the law's ticks a second (0: the host's 800; the served host's loop: 200 at most, REAL streams 120)
    guard: float = 0.0  # mm: a way that itself goes farther out than this is not walked (the law steps, as where `plan()` finds none; 0: off)
    strict: float = 0.0  # mm: a way that goes farther than this from the segment between its start and the target is not walked (0: off)
    off: str = ""  # a ball farther than <mm> from where its way has it: "drop:<mm>" the way is dropped | "replan:<mm>" it is planned again from the ball
    edge: str = ""  # while the estimate is 118 mm out or more: "noway" the way is dropped | "bias0" the law reads bias 0 | "both"
    a0: str = ""  # the acceleration a way starts from: "" the law's own (tilt + bias) | "tilt" (without the bias)
    lite: bool = False  # the light plant (lite.py): exploring only
    truth: str = ""  # the ball on the plate when the host does not know it (hw/ballsample.py spec)


def _peak(way) -> float:
    """mm: how far from the middle a way goes."""
    return max(float(np.hypot(*way.at(x)[0])) for x in np.linspace(0, way.duration, 60))


def _strays(way, p0, p1) -> float:
    """mm: how far a way goes from the segment between p0 and p1 (sideways, or past either end)."""
    d = np.asarray(p1, float) - p0
    n2 = float(d @ d)
    out = 0.0
    for x in np.linspace(0, way.duration, 60):
        q = way.at(x)[0] - p0
        s = min(1.0, max(0.0, float(q @ d) / n2)) if n2 > 1e-12 else 0.0
        out = max(out, float(np.hypot(*(q - s * d))))
    return out


class Probe(Balancer):
    """The branch's law, read (and, by a Variant, one part of it changed)."""

    v: Variant
    plant: Plant
    rows: list
    ways: list

    def attach(self, mode):
        self.mode = mode

    def _way(self, t, est):
        due = self.way_due
        super()._way(t, est if self.v.a0 != "tilt" else {**est, "bias": np.zeros(2)})
        if due and self.v.guard and self.way is not None and _peak(self.way) > self.v.guard:
            self.way = None
        if due and self.v.strict and self.way is not None and _strays(self.way, est["pos"], self.r) > self.v.strict:
            self.way = None

    def rate_at(self, a_norm, h):
        return super().rate_at(a_norm, h) * self.v.rate

    def __call__(self, t, est):
        v = self.v
        if est["ok"]:
            est = dict(est)
            if v.est.startswith("truth"):
                s = self.plant.ball_state()
                est["pos"], est["vel"] = s["pos"][:2].copy(), s["vel"][:2].copy()
                if v.est == "truth0":
                    est["bias"] = np.zeros(2)
            if v.bias == "zero":
                est["bias"] = np.zeros(2)
            elif v.bias.startswith("cap:"):
                est["bias"] = balancer._clip(est["bias"], float(v.bias[4:]))
            if v.edge and math.hypot(*est["pos"]) >= EDGE_MM - 7:
                if v.edge in ("noway", "both"):
                    self.way, self.way_due = None, False
                if v.edge in ("bias0", "both"):
                    est["bias"] = np.zeros(2)
            if v.off and self.way is not None:
                what, mm = v.off.split(":")
                if math.hypot(*(est["pos"] - self.way.at(t - self.way_t0)[0])) > float(mm):
                    self.way, self.way_due = (None, False) if what == "drop" else (self.way, True)
        due = self.way_due and est["ok"] and self.spec.plan > 0
        pose = super().__call__(t, est)
        if due:
            w = self.way
            pk = None if w is None else _peak(w)
            self.ways.append((t, None if w is None else w.duration, pk, *est["pos"], *est["vel"], *(self.a + est["bias"]), *self.r))
        if est["ok"]:
            r = self.r if self.way is None else self.way.at(t - self.way_t0)[0]
            self.rows.append((t, *est["pos"], *est["vel"], *est["bias"], *r, *self.a, *self.x1))
        else:
            self.rows.append((t, *[math.nan] * 8, *self.a, *self.x1))
        return pose


class Held:
    """The law asked `hz` times a second and its answer held between, as the served host's loop does (host/served/rtrun.py RtRunner._loop), and the
    daemon's engine between it and the drives where one is given."""

    def __init__(self, mode: Balance, host, hz: int, engine):
        self.mode, self.host, self.engine = mode, host, engine
        self.every = 1 if not hz else max(1, round(host.rate / hz))
        self.n, self.last, self.t = 0, None, None
        self.own = mode.pose
        mode.pose = self.pose

    def pose(self, t, host):
        if self.mode.approach is not None:
            return self.own(t, host)
        fresh = self.n % self.every == 0
        if fresh:
            self.last = self.own(t, host)
        self.n += 1
        h, self.t = 1 / host.rate if self.t is None else t - self.t, t
        return self.last if self.engine is None else self.engine.step(self.last, fresh, h)


def feed(mode: Balance, v: Variant):
    """The camera's frames on their way to the host: missing, doubled, late."""
    if not (v.drop or v.dup or v.late or v.hide):
        return
    h0, h1 = (float(x) for x in v.hide.split(":")) if v.hide else (0.0, 0.0)
    mode.move_t = -math.inf
    own, n, queue = mode.frame, [0], []
    k, ms = (int(x) for x in v.late.split(":")) if v.late else (0, 0)

    def frame(f, host):
        n[0] += 1
        while queue and queue[0].ready <= f.ready:  # (a frame held back comes with the next one after its time)
            own(queue.pop(0), host)
        if v.drop and n[0] % v.drop == 0:
            return
        if v.hide and h0 <= f.t - mode.move_t < h0 + h1:
            f = replace(f, px=None, d_px=None)
        if k and n[0] % k == 0:
            queue.append(replace(f, ready=f.ready + ms * 1e-3))
            return
        own(f, host)
        if v.dup:
            own(f, host)

    mode.frame = frame


class Force:
    """What acts on the ball from outside: a push, and with `wall` a rail at EDGE_MM: a spring and damper on the ball's centre while it is past it (150 rad/s, half of critical), in the plate's plane."""

    W, Z = 150.0, 0.5

    def __init__(self, plant: Plant, wall: bool):
        self.p, self.on, self.wall = plant, 0.0, wall
        self.ext = np.zeros(3)  # N, world: a push from outside
        self.grip = None  # mm, plate: where a hand holds the ball (the same spring)
        self.m = plant.ball.mass * (1 + plant.ball.k)

    def __call__(self, p):
        p.push[:] = self.ext
        if not p.placed:
            return
        if self.grip is not None:
            s = p.ball_state()
            f = -(self.W**2) * (s["pos"][:2] - self.grip) - 2 * self.W * s["vel"][:2]
            R, _ = p.plate_frame()
            p.push[:] = self.m * 1e-3 * (R @ np.array([*f, 0.0]))
            return
        if not self.wall:
            return
        s = p.ball_state()
        x, v = s["pos"][:2], s["vel"][:2]
        r = math.hypot(*x)
        if r <= EDGE_MM or abs(s["pos"][2]) > 20:
            self.on = 0.0
            return
        u = x / r
        f = min(0.0, -self.W**2 * (r - EDGE_MM) - 2 * self.Z * self.W * float(v @ u))
        R, _ = p.plate_frame()
        p.push[:] += self.m * f * 1e-3 * (R @ np.array([*u, 0.0]))
        self.on = -f


def advance(trial: Trial, duration: float, every: float = 0.005) -> dict:
    """Trial.run's log of `duration` s, stepped by the runner's own batches (host/session/runner.py advance) instead of one Python step at a time;
    review-scripts/check_bench.py compares the two."""
    if getattr(trial, "lite", False):
        return trial.advance(duration)
    p, est = trial.plant, trial.mode
    dt = p.m.opt.timestep
    step = round(every / dt)
    end = p.s + round(duration / dt)
    rows = []
    nan2 = np.full(2, np.nan)
    while p.s < end:
        stop = min((p.s // step + 1) * step, end)
        trial.runner.advance((stop - 0.5) * dt)
        b, e = p.ball_state(), est.est.state()
        rows.append((p.t, b["pos"][:2], b["vel"][:2], e.get("pos", nan2), e.get("vel", nan2), e.get("bias", nan2), trial.host.setpoint.copy(), p.pose(), b["pos"][2]))
    cols = ("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "gap")
    return {c: np.array([r[i] for r in rows]) for i, c in enumerate(cols)}


def follower(rt: str, home, c, cone):
    from rtbridge import Engine, Follower

    kind, _, rest = rt.partition(":")
    if kind == "filter":
        return Follower(home, *map(float, rest.split(":")))
    return Engine(home, c, cone, rest)


def setup_lite(ball: str, v: Variant, seed: int, level, camera: CameraSpec | None):
    """`setup` on the light plant."""
    import lite
    from host.machine.balllag import ball_lag
    from host.rules.dynamics import model_for
    from host.safety.accel import A_PLAN
    from hw.ballsample import resolve
    from kin.crank import CrankIK

    nominal = BALLS[ball]
    ms = json.loads((Path(__file__).resolve().parents[1] / "web/assets/motion_space.json").read_text())["home"]
    home, cone = np.array(ms["pose"], float), ms["balance"]["balls"][ball]["cap"]
    tau = ball_lag(ball)
    p = lite.LitePlant(resolve(v.truth) if v.truth else nominal, home, camera or CameraSpec(fps=lite.fps()), seed, tau, level)
    c = np.array([0.0, 0.0, p.plate_top + (1 + nominal.k) * nominal.radius_mm])
    ctl = dict(v.ctl)
    if v.way == "none":
        ctl["plan"] = 0.0
    law = Probe(nominal.k, c, cone * v.cap, replace(ControlSpec(), **ctl), lag=tau)
    law.v, law.plant, law.rows, law.ways = v, p, [], []
    law.bound(CrankIK(p.rig), home, A_PLAN, model_for(p.rig).crank_speed_max)
    host = lite.LiteHost(home, p.center)
    mode = Balance(law, nominal.k, nominal.radius_mm, p.cam, replace(KFSpec(), **v.kf), tau, base=home)
    law.attach(mode)
    trial = lite.LiteTrial(p, mode, host)
    feed(mode, v)
    if v.rt or v.hz:
        engine = None
        if v.rt:
            engine = follower(v.rt, home, c, cone)
        Held(mode, host, v.hz, engine)
    trial.force = Force(p, v.rail)
    trial.runner.on_tick.append(trial.force)
    trial.advance(WARMUP)
    return trial, law, p


def setup(ball: str, v: Variant, seed: int, level=(0.0, 0.0), camera: CameraSpec | None = None):
    """(trial, law, plant): evals/scenarios.py run's trial, warmed up with no ball."""
    balancer.plan = {"fair": plan_fair, "none": plan_fair, "shares": _plan_own, "line": plan_line}[v.way]
    if v.lite:
        return setup_lite(ball, v, seed, level, camera)
    nominal = BALLS[ball]
    if v.truth:
        from hw.ballsample import resolve

        p = Plant(resolve(v.truth))
    else:
        p = Plant(nominal)
    cone = tilt_cap(p, nominal) * v.cap
    ctl = dict(v.ctl)
    if v.way == "none":
        ctl["plan"] = 0.0
    tau = lag(ball)
    law = Probe(nominal.k, pivot(p) if not v.truth else np.array([0.0, 0.0, p.plate_top + (1 + nominal.k) * nominal.radius_mm]), cone, replace(ControlSpec(), **ctl), lag=tau)
    law.v, law.plant, law.rows, law.ways = v, p, [], []
    trial = Trial(p, law, camera=camera or CameraSpec(), kf=replace(KFSpec(), **v.kf), lag=tau, seed=seed, level=tuple(level), base=tuple(p.home), host_ball=nominal)
    law.attach(trial.mode)
    feed(trial.mode, v)
    if v.rt or v.hz:
        engine = None
        if v.rt:
            engine = follower(v.rt, p.home, pivot(p), p.tilt_cap)
        Held(trial.mode, trial.host, v.hz, engine)
    trial.force = Force(p, v.rail)
    trial.runner.on_tick.append(trial.force)
    advance(trial, trial.t_base - p.t + WARMUP)
    return trial, law, p


def shove_of(n: int) -> tuple[float, float]:
    """(s after the move's start, direction deg) of the n-th move's push: spread by two irrationals, independent of the move's own."""
    return round((n * 0.6180339887 + 0.31) % 1.0 * 2.0, 4), (n * 99.5078 + 41.0) % 360.0


def push_at(trial, p, ext, when: float, deg: float, dv: float, hold: float = 0.1) -> None:
    """A force on the ball's centre for `hold` s, level in the world, that gives a rolling ball `dv` mm/s towards `deg`."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    F = p.ball.mass * (1 + p.ball.k) * dv / hold * 1e-3 * np.array([c, s, 0.0])
    trial.runner.at(when, lambda q: ext.__setitem__(slice(None), F))
    trial.runner.at(when + hold, lambda q: ext.__setitem__(slice(None), 0.0))


def _stay(t, r, bias, since: float) -> dict:
    """After an edge: how long the ball was at it (s with r within 2 mm of EDGE_MM or past it), when it came in for good (s after the move's start
    or the target's return: from then on within 20 mm of the middle; None: not within the window), and the filter's largest bias."""
    late = np.flatnonzero((r > 20.0) & (t >= since))
    last = int(late[-1]) + 1 if len(late) else int(np.searchsorted(t, since))
    return {
        "at_edge_s": round(float((r >= EDGE_MM - 2).mean() * (t[-1] - t[0])), 3),
        "in20_s": round(float(t[last] - since), 2) if last < len(t) else None,
        "bias_max": round(float(np.nanmax(np.hypot(*bias.T), initial=0.0)), 0),
    }


def move(n: int, radii=RADII) -> tuple[float, float, float]:
    """(radius, angle deg, ...) of the n-th move: the radii in turn, the directions spread by the golden angle."""
    return radii[n % len(radii)], (n * GOLDEN) % 360.0


def chain(job: dict) -> dict:
    """`n` moves of the pattern in one run from move `first`; a ball off the plate is put back on the middle 1.5 s before the next move."""
    v, ball, seed = Variant(**job["v"]), job.get("ball", "tennis"), job["seed"]
    n, first, radii = job.get("n", 4), job.get("first", 0), tuple(job.get("radii", RADII))
    kind = job.get("kind", "out")
    t_wall = time.time()
    level, cam = job.get("level", (0.0, 0.0)), CameraSpec(**job["cam"]) if job.get("cam") else None
    if job.get("swap"):  # an unknown ball, level error and camera a run (evals/randomballs.py's draws), the host believing `ball`
        from evals.randomballs import draw

        v = replace(v, truth=f"rand:{seed}" if job["swap"] == "rand" else job["swap"])
        level, cam = draw(seed)
    trial, law, p = setup(ball, v, seed, level, cam)
    t0 = p.t
    p.place_ball((0, 0))
    out_s, every = job.get("out", OUT_S), job.get("every", EVERY_S)
    moves = []
    logs = []
    ext = trial.force.ext
    logs.append(advance(trial, START_S))
    for i in range(n):
        R, ang = move(first + i, radii)
        u = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang))])
        T = p.t
        trial.mode.move_t = T
        here = p.ball_state()["pos"][:2].copy()
        if kind == "out":
            trial.runner.at(T, lambda q, x=R * u: law.set_target(x))
            trial.runner.at(T + out_s, lambda q: law.set_target((0.0, 0.0)))
            if job.get("shove"):  # and a push of 0.1 s that gives a rolling ball `shove` mm/s, some time in the 2 s from the move's start, any way
                when, way = shove_of(first + i)
                push_at(trial, p, ext, T + when, way, job["shove"])
        elif kind == "kick":  # a flick: R·kick mm/s at once, and `then` s later the target set (again) to the middle
            trial.runner.at(T, lambda q, d=u * R * job["kick"]: q.kick((*d, 0.0)))
            if "then" in job:
                trial.runner.at(T + job["then"], lambda q: law.set_target((0.0, 0.0)))
        elif kind == "edge":  # the ball found at rest `at` mm out along the direction (a hand puts it there), target the middle
            trial.runner.at(T, lambda q, x=job["at"] * u: q.place_ball(x))
        elif kind == "held":  # a hand puts the ball `at` mm out, holds it there `hold` s and lets go, target the middle
            trial.runner.at(T, lambda q, x=job["at"] * u: (q.place_ball(x), setattr(trial.force, "grip", x)))
            trial.runner.at(T + job["hold"], lambda q: setattr(trial.force, "grip", None))
        else:  # "push": a force on the ball's centre for 0.3 s that rolls it at `R`·10 mm/s² on a level plate, along the direction
            Rm, _ = p.plate_frame()
            d = Rm @ [*u, 0.0]
            d[2] = 0
            F = p.ball.mass * (1 + p.ball.k) * R * job.get("push", 10.0) * 1e-3 * d / np.linalg.norm(d)
            trial.runner.at(T, lambda q, F=F: ext.__setitem__(slice(None), F))
            trial.runner.at(T + job.get("hold", 0.3), lambda q: ext.__setitem__(slice(None), 0.0))
        a = advance(trial, every - 1.5)
        off = np.hypot(*a["pos"].T) > 145
        gone = bool(off.any() or (a["gap"] < -5).any() or (a["gap"] > 30).any())
        if gone:
            ext[:] = 0.0
            law.set_target((0.0, 0.0))
            p.place_ball((0, 0))
        b = advance(trial, 1.5)
        late_loss = not gone and bool((np.hypot(*b["pos"].T) > 145).any())
        t = np.r_[a["t"], b["t"]] - T
        pos = np.r_[a["pos"], b["pos"]]
        r = np.hypot(*pos.T)
        k_ = len(a["t"]) if gone else len(t)  # (after a loss: up to the ball's return)
        hit = np.flatnonzero(r[:k_] >= EDGE_MM)
        along = pos @ u
        o = t < out_s
        side = pos @ np.array([-u[1], u[0]])
        moves.append(
            {
                "i": first + i,
                "seed": seed,
                "R": R,
                "ang": round(ang, 1),
                "from": here.round(1).tolist(),
                "contact": bool(len(hit)),
                "t_contact": round(float(t[hit[0]]), 3) if len(hit) else None,
                "leg": None if not len(hit) else ("out" if t[hit[0]] < out_s else "back"),
                "at": pos[hit[0]].round(1).tolist() if len(hit) else None,
                "lost": gone or late_loss,
                "max_r": round(float(r[:k_].max()), 1),
                "over_out": round(float((along[o] - R).max()), 1),
                "over_back": round(float((-along[~o & (np.arange(len(t)) < k_)]).max(initial=0.0)), 1),
                "side": round(float(np.abs(side[:k_]).max()), 1),
                "end_r": round(float(np.median(r[t > every - 0.5])), 1),
                **_stay(t[:k_], r[:k_], np.r_[a["bias"], b["bias"]][:k_], out_s if kind == "out" else job["hold"] if kind == "held" else 0.0),
                "peak_tilt": round(float(np.hypot(*a["cmd"][:, 3:5].T).max()), 1),
                "T": round(T - t0, 3),
            }
        )
        logs += [a, b]
        if late_loss:
            law.set_target((0.0, 0.0))
            p.place_ball((0, 0))
            logs.append(advance(trial, 1.5))
    out = {"moves": moves, "wall": round(time.time() - t_wall, 1), "plans": dict(plans)}
    if job.get("keep"):
        job = {**job, "keep": f"{job['keep']}_{seed}.npz"} if not job["keep"].endswith(".npz") else job
        keep = ("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "gap")
        np.savez_compressed(
            job["keep"],
            **{k: np.concatenate([x[k] for x in logs]) for k in keep},
            law=np.array(law.rows),
            ways=np.array([[math.nan if x is None else x for x in w] for w in law.ways], float),
            t0=t0,
            omega=law.omega,
            a_cap=law.a_cap,
            w_cap=law.w_cap,
            K=law.K,
        )
    return out


def jobs(v: dict, total: int, per: int = 4, **kw) -> list[dict]:
    return [{"v": v, "seed": s, "first": s * per, "n": per, **kw} for s in range(math.ceil(total / per))]


FROM_MM = 10.0


def fair_starts(moves: list[dict]) -> list[dict]:
    """The moves without those that began more than FROM_MM out right after a loss in the same run: the bench puts the ball back on a plate that may still
    be tilted, and it can be gone again before the next move. That is the loss before once more, no move of its own."""
    lost = {(m["seed"], m["i"]) for m in moves if m["lost"]}
    out, left = [], set()
    for m in moves:
        before = (m["seed"], m["i"] - 1)
        if math.hypot(*m["from"]) > FROM_MM and (before in lost or before in left):
            left.add((m["seed"], m["i"]))
        else:
            out.append(m)
    return out


def summary(moves: list[dict]) -> dict:
    """Contacts first, then the overshoot; over `fair_starts`."""
    told, moves = len(moves), fair_starts(moves)
    if not moves:
        return {"moves": 0, "left_out": told}
    c = [m for m in moves if m["contact"]]
    by = {R: [m for m in moves if m["R"] == R] for R in sorted({m["R"] for m in moves})}
    pc = lambda key, q: round(float(np.percentile([m[key] for m in moves], q)), 1)
    return {
        "moves": len(moves),
        "left_out": told - len(moves),  # (`fair_starts`)
        "contacts": len(c),
        "lost": sum(m["lost"] for m in moves),
        "on_the_way_out": sum(m["leg"] == "out" for m in c),
        "on_the_way_back": sum(m["leg"] == "back" for m in c),
        "contacts_by_radius": {int(R): f"{sum(m['contact'] for m in ms)}/{len(ms)}" for R, ms in by.items()},
        "over_out_p50_p90_max": [pc("over_out", 50), pc("over_out", 90), pc("over_out", 100)],
        "over_back_p50_p90_max": [pc("over_back", 50), pc("over_back", 90), pc("over_back", 100)],
        "max_r_p50_p90_max": [pc("max_r", 50), pc("max_r", 90), pc("max_r", 100)],
        "end_r_p50_p90_max": [pc("end_r", 50), pc("end_r", 90), pc("end_r", 100)],
    }


def sweep(named: dict[str, list[dict]], workers: int = 4) -> dict[str, dict]:
    """Every named set of jobs on one pool: {name: {summary, moves}}."""
    flat = [(name, j) for name, js in named.items() for j in js]
    out: dict[str, list] = {name: [] for name in named}
    with procpool.pool(workers) as ex:
        for (name, _), res in zip(flat, ex.map(chain, [j for _, j in flat]), strict=True):
            out[name] += res["moves"]
    return {name: {"summary": summary(ms), "moves": ms} for name, ms in out.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--sets", required=True, help="JSON {name: {v: {...Variant}, ...job}} or @file")
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("--per", type=int, default=4)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    sets = json.loads(Path(a.sets[1:]).read_text() if a.sets.startswith("@") else a.sets)
    named = {}
    for name, s in sets.items():
        s = dict(s)
        named[name] = jobs(s.pop("v", {}), s.pop("total", a.n), s.pop("per", a.per), **s)
    res = sweep(named, a.j)
    Path(a.o).parent.mkdir(parents=True, exist_ok=True)
    Path(a.o).write_text(json.dumps({"sets": sets, "results": res}))
    for name, r in res.items():
        print(name, json.dumps(r["summary"]))


if __name__ == "__main__":
    os.environ.setdefault("SP2_NO_JOBDESK", "cloud session: no jobdesk available")
    main()
