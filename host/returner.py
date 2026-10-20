"""Return: the host strikes a ball coming in so it flies to a target, without catching it first.

The plate waits level at home (the strike sheets' s = 0: returning/sheet.py). Frames feed the flight
estimator (host/flight.py; its surface the plan's plate top at the center). Once a flight is known
well enough (`n_min` frames, σ_vz ≤ `sigma_vz`) it is planned (returning/plan.py: the strike sending it
to `target`, least σ_L, every limit checked) from the plan as it will stand `plan_delay` s after the
frame (the planner's budget; its wall time kept in `stats`), cut there + lag; later frames replan it
while the contact is more than `commit` s away. A plan replaced while another waits to take over takes
over at that one's time (host/catch.py's rule: frames come 8.3 ms apart, plans take ~10 ms), and one
that would step the setpoint where it takes over is never sent (`stats.jumps`).

After the strike the plan brakes and glides back to the wait pose; once it is there and the ball is
gone (unseen for the flight's `lost` s, or seen leaving), the next ball is waited for. `struck`
counts strikes executed; each one's plan (contact, plate, v', σ_L, predicted landing) is kept.

`learn`: every contact the filter sees (a strike, a bounce off the waiting plate) measures the ball's
restitution scale κ over the law (returning/restitution.py) from the frames around it, SPAN s after it (or
when the filter starts the next flight); the planner then plans with the law × κ and σ_e its posterior σ.
Each new flight adds the estimate's per-throw process noise; a new Return (another ball, the mode
re-entered) starts from the prior.
    target: world mm, the point the ball should come down through (its height: the landing plane)
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

from balance.ball import BALLS, Ball
from balance.camera import Camera
from catching.machine import fresh
from catching.oracle import WINDOW, path_until
from catching.stroke import LAG
from catching.traj import Path
from returning.early import POLICY, arrival, ready
from returning.limits import sheet_pose_ab
from returning.plan import Planner, Strike
from returning.restitution import SPAN, Restitution
from returning.strike import law

from .extfeed import ReturnExt
from .flight import Flight, FlightSpec
from .plan import plan_path
from .rate import RATE
from .retlearn import Learner

STATS, HISTORY = 20000, 50
RADIUS = 140.0  # mm: the plate's (rig.json platform radius)
EARLY = "early"  # the phase of a plan made on a launch, before the camera's flight
ON_LINE = 1e-3  # mm, deg: closer to the centre line the sheets start there (an approach ends a hair short of home)
GLIDES = 3  # glides home ending off the line before Return holds ("off line": the IK refused the way)


class _Glide:
    """Minimum-jerk pose-space move a -> b (mm, deg), drive-slow: the way home without a planner (automodes gives one)."""

    def __init__(self, a, b):
        self.a, self.d = np.asarray(a, float), np.asarray(b, float) - np.asarray(a, float)
        self.T = max(0.5, 1.875 * np.linalg.norm(self.d[:3]) / 150.0, 1.875 * np.abs(self.d[3:]).max() / 40.0)

    def __call__(self, t: float) -> np.ndarray:
        x = min(max(t / self.T, 0.0), 1.0)
        return self.a + self.d * (x ** 3 * (10 - 15 * x + 6 * x * x))


@dataclass(frozen=True)
class ReturnSpec:
    n_min: int = 4  # frames of a flight before it is planned
    sigma_vz: float = 80.0  # mm/s
    commit: float = 0.03  # s: no replan once the contact is closer (its window's half and a frame)
    every: float = 0.03  # s between replans of a flight (a plan costs ~10 ms: on every 120 Hz frame it was 0.5 s of
    # CPU a throw, the live session's RTF), and always the last frame before the commit
    plan_delay: float = 0.015  # s from a frame's arrival to its plan in force (the planner: ~9 ms on oscar)
    lag: float = LAG  # s: setpoint ahead of the plan (catching/stroke.py)
    rise: float = 0.5  # s from where it starts to the wait pose
    learn: bool = True  # κ from the contacts seen (returning/restitution.py)
    early: bool = True  # plan on a known launch (`expect`) when the camera would see it too late (returning/early.py)


SPEC = ReturnSpec()


AIM = {"distance": 1000.0, "azimuth": 180.0, "height": 0.0}  # mm, deg, mm: the live session's target at start


def of(live, approach) -> "Return":
    """The live session's Return (host/live.py): its ball and camera, home first (`approach`), the target set."""
    a = live.return_aim
    target = target_of(live.sensor.cam, float(live.plant.home[2]), a["distance"], a["azimuth"], a["height"])
    home = np.asarray(live.plant.home, float)
    glide = lambda sp: plan_path(live.motion.planner, RATE, [np.asarray(sp, float), home], 0.5)  # noqa: E731
    return Return(BALLS[live.ball], live.sensor.cam, target, approach=approach, base=live.plant.home, glide=glide)


def target_of(cam: Camera, z_b: float, distance: float, azimuth: float, height: float = 0.0) -> np.ndarray:
    """World mm: `distance` mm from the machine's axis toward `azimuth` deg, `height` mm above the plate top
    at home (the sheets' z_b)."""
    a = np.radians(azimuth)
    return cam.center + np.array([distance * np.cos(a), distance * np.sin(a), z_b + cam.plate_top + height])


def _pose(z_b: float, a: float, b: float, s: float) -> np.ndarray:
    """returning/limits.py sheet_pose_ab for one pose, in scalars (every tick: the numpy one is ~30 µs)."""
    th = math.radians(math.hypot(a, b))
    sc = math.sin(th) / th if th > 1e-12 else 1.0
    nx, ny, nz = sc * math.radians(a), sc * math.radians(b), math.cos(th)
    pitch = math.asin(nx)
    roll = math.asin(max(-1.0, min(1.0, -ny / math.cos(pitch))))
    return np.array([s * nx, s * ny, z_b + s * nz, math.degrees(roll), math.degrees(pitch), 0.0])


class Return(Learner, ReturnExt):
    def __init__(self, ball: Ball, cam: Camera, target, spec: ReturnSpec = SPEC,
                 flight_spec: FlightSpec = FlightSpec(), approach=None, base=None, glide=None):
        """approach: (plan, t0) run first (the way home); glide(setpoint) -> a plan home from wherever the setpoint
        is when the sheets start off the centre line (None: _Glide)."""
        self.ball, self.cam, self.spec, self.approach = ball, cam, spec, approach
        fresh()  # the assets as they are now (a rebuild since: new sheets, rates; catching/machine.py)
        self.planner = Planner(ball, law(ball), target, cam.center, cam.plate_top, RADIUS)
        self.kappa = Restitution(self.planner.law)
        self.z_b = self.planner.z_b
        if base is not None and np.abs(np.asarray(base, float) - sheet_pose_ab(self.z_b, 0, 0, 0)).max() > 1e-6:
            raise ValueError(f"Return waits at the sheets' origin {sheet_pose_ab(self.z_b, 0, 0, 0)}, not {base}")
        self.target = np.asarray(target, float)
        self.flight = Flight(cam, ball, self._surface, flight_spec)
        self.kappa.c = self.flight.c
        self.frames: deque = deque(maxlen=int(4 * SPAN * 120))  # (t, point, covariance): the contacts' fits
        self.contacts: list[float] = []  # the filter's contacts (frame t) waiting for their frames after
        self.paths: tuple | None = None  # (a, b, s) Paths in force
        self.pending: tuple | None = None  # (t in force, paths, strike)
        self.strike: Strike | None = None  # the plan in force's
        self.phase = None  # the flight (resets) the plan in force is for
        self.struck = 0
        self.past: deque = deque(maxlen=HISTORY)  # every strike executed (Strike)
        self.seen = None
        self.held: np.ndarray | None = None  # the setpoint held: GLIDES glides home did not reach it (state: "off line")
        self.glide = glide or (lambda sp: _Glide(sp, sheet_pose_ab(self.z_b, 0, 0, 0)))
        self.glides = 0
        self.came: np.ndarray | None = None  # the approach's end, once it is over
        self.last = -np.inf  # host time of the last plan tried
        self.info: dict = {}
        self.stats = {"tick_s": deque(maxlen=STATS), "plan_s": deque(maxlen=STATS), "plans": 0, "failed": 0,
                      "jumps": 0, "binding": {}, "early": 0}
        self.early: dict | None = None  # the last launch's decision (`expect`)

    def set_target(self, target) -> None:
        """A new target (world mm): plans from the next frame on aim there (a plan in force is kept)."""
        self.target = np.asarray(target, float)
        self.planner.T = self.target

    def _surface(self, t: float) -> tuple[float, float]:
        if self.paths is None:
            return -np.inf, 0.0
        s = self.paths[2]
        return self.cam.center[2] + self.z_b + self.cam.plate_top + s.at(t), s.at(t, 1)

    def _rest(self, t: float, s0: float) -> tuple:
        return tuple(Path(x, t).to(t + self.spec.rise, (0.0, 0, 0)) for x in (0.0, 0.0, s0))

    def pose(self, t: float, host) -> np.ndarray:
        if self.approach is not None:
            plan, ta = self.approach
            if t - ta < plan.T:
                return np.asarray(plan(t - ta), float)
            self.came = np.asarray(plan(plan.T), float)  # where it was commanded to (the setpoint lags it a hair)
            self.approach = None
        t0 = time.perf_counter()
        if self.held is not None:
            return self.held
        if self.paths is None:
            sp = np.asarray(host.setpoint if self.came is None else self.came, float)
            if np.abs(np.delete(sp - sheet_pose_ab(self.z_b, 0, 0, 0), 2)).max() > ON_LINE:  # off the centre line:
                if self.glides >= GLIDES:  # home did not take (the IK refused the way): hold, never raise on the tick
                    self.held = sp.copy()
                    return self.held
                self.glides += 1
                self.approach = (self.glide(sp), t)  # home first, then the sheets
                return np.asarray(self.approach[0](0.0), float)
            self.paths = self._rest(t, sp[2] - self.z_b)
        if self.pending and t >= self.pending[0]:
            _, self.paths, self.strike = self.pending
            self.pending = None
        st = self.strike
        if st is not None and t > st.t_c + WINDOW and st not in self.past:
            self.past.append(st)
            self.struck += 1
        f, paths = self.flight, self.paths
        assert paths is not None
        if self.pending is None and (f.x is not None and t - f.seen > f.spec.lost and (st is None or t > paths[2].t)
                                     or f.x is None and st is not None and t > paths[2].t):  # (an early plan never seen)
            self.flight.reset()  # gone: wait for the next one
            self.strike, self.phase = None, None
        tl = t + self.spec.lag
        pose = _pose(self.z_b, *(p.at(tl) for p in paths))
        self.stats["tick_s"].append(time.perf_counter() - t0)
        return pose

    def state(self, t: float) -> dict:
        """For the pages: phase, strikes so far, the target (world mm), the strike planned or last
        executed (contact t, tilt θ φ deg, normal speed u mm/s, flight time, v' mm/s, σ_L mm, its
        outgoing arc's predicted landing), the estimate."""
        est = self.flight.at(self.flight.t) if self.flight.x is not None else {"ok": False}
        st = self.strike if self.strike is not None else (self.past[-1] if self.past else None)
        ahead = self.strike is not None and self.strike.t_c > t
        phase = ("off line" if self.held is not None else "approaching" if self.approach is not None else "planned" if ahead
                 else "struck" if self.strike is not None else "resting" if est["ok"] and est["landed"]
                 else "watching" if est["ok"] else "waiting")
        out = {"phase": phase, "struck": self.struck, "target": self.target.tolist(),
               "binding": self.info.get("binding"), "early": self.early, "onLaunch": self.phase == EARLY,
               "est": None if not est["ok"] else {"t": est["t"], "pos": np.asarray(est["pos"]).tolist(),
                                                     "vel": np.asarray(est["vel"]).tolist()}}
        if st is not None:
            out["strike"] = {"t": st.t_c, "theta": st.theta, "phi": st.phi, "u": st.u, "tf": st.tf,
                             "contact": st.C.tolist(), "vOut": st.v_out.tolist(), "sigmaL": st.sigma_L, "use": st.use}
        return out

    def frame(self, f, host) -> None:
        self.seen = f
        if f.px is None or self.paths is None or self.ext_only:
            return
        R, _ = host.belief(f.t)
        b0, r0 = self.flight.bounces, self.flight.resets
        self.flight.frame(f, R)
        if self.spec.learn:
            self._learn(f, R, b0, r0 != self.flight.resets)
        self._plan(max(f.ready, host.t))

    def expect(self, p, v, t: float) -> dict:
        """A launch the host is told of (the pitcher's release: world mm, mm/s, at host time t; host/commands.py).
        If the camera's estimate of its flight would come later than POLICY s before the ball reaches the plate
        (returning/early.py), the strike is planned on that flight now, from the plan in force; the camera's
        frames then refine it as any plan. Waiting only (no plan in force or waiting). -> the decision."""
        out: dict = {"t": t, "commit": False, "planned": False}
        if (not self.spec.early or self.paths is None or self.held is not None or self.approach is not None
                or self.strike is not None or self.pending is not None):
            self.early = out
            return out
        top_z = self.cam.center[2] + self.z_b + self.cam.plate_top
        tt, X = self.planner.incoming(t, p, v)
        k = arrival(tt, X[:, :3], X[:, 3:], self.ball.radius * 1e3, top_z)
        seen = ready(self.cam, self.ball, tt, X[:, :3], self.spec, top_z) if k is not None else None
        out["lead"] = None if k is None or seen is None else float(tt[k] - seen)  # None: never in time (or no arrival)
        if k is None or (seen is not None and tt[k] - seen >= POLICY):
            self.early = out
            return out
        out["commit"] = True
        t_in = t + self.spec.plan_delay
        cut = t_in + self.spec.lag
        start = tuple(path_until(q, cut) for q in self.paths)
        t0 = time.perf_counter()
        new, self.info = self.planner.plan(cut, start, t, np.asarray(p, float), np.asarray(v, float))
        self.stats["plan_s"].append(time.perf_counter() - t0)
        if new is not None:
            self.pending, self.phase = (t_in, (new.a, new.b, new.s), new), EARLY
            self.stats["early"] += 1
            out["planned"] = True
        self.early = out
        return out

    def _plan(self, now: float) -> None:
        s, est = self.spec, self.flight.at(now)
        if not est["ok"] or est["n"] < s.n_min or est["sigma_vz"] > s.sigma_vz:
            return
        planned = self.pending[2] if self.pending else self.strike
        phase = self.flight.resets
        if self.phase == EARLY and planned is not None:
            self.phase = phase  # the camera's flight is the launch's: refined from the early plan, its commit rules        if planned is not None and phase == self.phase:
            left = planned.t_c - now
            if left < s.commit + s.plan_delay:
                return  # committed (or struck: the way back is the plan's)
            if now - self.last < s.every and left > s.commit + s.plan_delay + 1 / 60:
                return  # refined at most every `every` s, and once more just before the commit
        self.last = now
        t_in = now + s.plan_delay
        base = self.pending[1] if self.pending else self.paths
        assert base is not None  # frames are taken once the paths are (frame())
        cut = t_in + s.lag
        start = tuple(path_until(p, cut) for p in base)
        t0 = time.perf_counter()
        try:
            new, self.info = self.planner.plan(cut, start, est["t"], est["pos"], est["vel"])
        finally:
            self.stats["plan_s"].append(time.perf_counter() - t0)
        if new is None:
            self.stats["failed"] += 1
            b = self.info.get("binding")
            self.stats["binding"][b] = self.stats["binding"].get(b, 0) + 1
            return
        paths = (new.a, new.b, new.s)
        if any(max(abs(q.at(cut, d) - p.at(cut, d)) for d in range(3)) > 1e-6 * (1 + abs(p.at(cut, 2)))
               for q, p in zip(paths, base)):
            self.stats["jumps"] += 1
            return
        self.stats["plans"] += 1
        self.phase = phase
        self.pending = (self.pending[0] if self.pending else t_in, paths, new)
