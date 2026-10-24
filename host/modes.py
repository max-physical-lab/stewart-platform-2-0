"""Balance: the host keeps a ball on the plate (camera -> filter -> balancer).

Each tick the estimator (balance/estimator.py) is advanced to now with the
input it believed held since the last tick, the policy (balance/control.py
Balancer, or any (t, estimate) -> pose) picks the next pose from the
estimate, and the estimator learns what that pose will do to the ball.
Frames update the estimator whenever they reach the host: the ball's pixel
read back onto the plate through the host's belief of the plate pose at the
exposure (host/host.py belief; balance/camera.py backproject).

The input model: the ball's acceleration on a plate at the pose the host
expects the platform to have, the setpoint through a first-order lag `lag`
(s; 0: the setpoint itself). The policy sees only the estimate. A ball no
frame has seen for LOST s is forgotten (taken away, fallen off, hidden):
the estimate starts over at the next sighting, the policy has none until
then (balance/control.py: it levels the plate). A ball seen in the air
(AIR_MM above the plate, from its apparent diameter) is not on the plate:
its sighting is kept (the camera saw it) but not read onto the plate.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Callable

import numpy as np

from balance.camera import Camera
from balance.estimator import BallKF, KFSpec, ball_accel
from balance.load import Load

Policy = Callable[[float, dict], np.ndarray]  # (t, estimate) -> pose [mm, deg]
LOST = 0.5  # s without a sighting
AIR_MM = 10.0  # a sighting this far above the plate (its apparent diameter's distance; σ 1.5–1.9 mm per px of
# diameter noise) is a ball in the air: read onto the plate it was a phantom 140 mm out that tilted the plate to
# its cap under a throw still 2.4 m up (Pitcher, process 273); host/catch.py hands over hops lower than this


class Balance:
    def __init__(self, policy: Policy, k: float, radius_mm: float, camera: Camera,
                 kf: KFSpec = KFSpec(), lag: float = 0.0, log: bool = True, base=None, approach=None):
        """`base`: the pose it balances about (the live machine: home); `approach`
        (plan, t0): a planned move there first (host/plan.py), from host time t0."""
        self.policy, self.k, self.radius, self.cam, self.lag, self.log = policy, k, radius_mm, camera, lag, log
        self.base = np.zeros(6) if base is None else np.asarray(base, float)
        self.approach = approach
        self.kf = kf
        self.est = BallKF(k, kf)
        self.load = Load(kf) if kf.load_min > 0 else None  # a load that stays (balance/load.py)
        self.expected = np.zeros(6)  # pose the host expects (lagged setpoint)
        self.last = None
        self.frames = []  # every frame that reached the host, with its reading (if log)
        self.seen = None  # the last of them

    def pose(self, t: float, host) -> np.ndarray:
        if self.approach is not None:  # going to base first: the filter runs (the camera reads), nothing is balanced
            plan, t0 = self.approach
            if t - t0 < plan.T:
                self.expected, self.last = host.setpoint.copy(), t
                self._predict(t, ball_accel(self.expected, self.k))
                return plan(t - t0)
            self.approach = None
        dt = 0.0 if self.last is None else t - self.last
        if self.lag <= 0:
            self.expected = host.setpoint.copy()  # what the host sent last tick
        self._predict(t, ball_accel(self.expected, self.k))
        if self.lag > 0 and dt > 0:
            self.expected += (host.setpoint - self.expected) * (1 - np.exp(-dt / self.lag))
        self.last = t
        if self.est.x is not None and t - self.est.seen > LOST:
            self.est = BallKF(self.k, self.kf)  # forgotten
            self.load = Load(self.kf) if self.load is not None else None
        see = getattr(self.policy, "see", None)  # a policy that reads the encoders (rl/policy.py RLPose)
        if see is not None:
            see(host.reads(t, self.base))
        est = self.est.state()
        if self.load is not None and est["ok"] and (L := self.load.held(t)) is not None:
            est["load"] = L  # balance/control.py adds it to the bias
        return self.base + np.asarray(self.policy(t, est), float)  # a translation: tilts add as they are

    def _predict(self, t: float, a: np.ndarray) -> None:
        """The filter (and the load test) to t with the input a held since their last time."""
        self.est.predict(t, a)
        if self.load is not None:
            self.load.tick(t, a)

    def frame(self, f, host) -> None:
        """A frame (balance/sensor.py Frame): read, filtered, kept with its reading.
        A frame can be ahead of the filter: while the machine is not on (stopped,
        a fault, off) or the pose is lost the host asks for no pose, so nothing
        predicted; the filter goes on to it with the host's setpoint (not on:
        the pose the encoders read; lost: the last one there was).
        (host/host.py `frame` has clamped a stamp later than the arrival.)"""
        if f.t > self.est.t:
            self._predict(f.t, ball_accel(host.setpoint, self.k))
        if f.px is not None:
            R, x = host.belief(f.t)
            if not self.aloft(f, R, x):
                f = replace(f, xy=self.cam.backproject(f.px, R, x, self.radius)[:2])
                self.est.correct(f.t, f.xy)
                if self.load is not None and self.est.x is not None:
                    self.load.frame(f.t, f.xy, self.est.x[:, 2], self.est.r)
        self.seen = f
        if self.log:
            self.frames.append(f)

    def take(self, t: float, host, est: dict) -> None:
        """A ball handed over at host time t (host/catch.py): its filter seeded with the flight
        estimate's position and velocity on the plate (world `est`, the host's belief of the plate)."""
        R, x = host.belief(t)
        p, v = R.T @ (est["pos"] - x), R.T @ est["vel"]
        kf = self.est
        kf.x = np.column_stack([p[:2], v[:2], np.zeros(2)])
        kf.P = np.diag([1.0, 50.0 ** 2, kf.spec.b0 ** 2])
        kf.t, kf.seen = t, est["seen"]
        self.load = Load(self.kf) if self.load is not None else None
        self.expected, self.last = host.setpoint.copy(), t
        if hasattr(self.policy, "reset"):
            self.policy.reset(t)

    def aloft(self, f, R: np.ndarray, x: np.ndarray, above: float = AIR_MM) -> bool:
        """The sighting is of a ball more than `above` mm above the plate (plate pose R, x); False
        without an apparent diameter to tell."""
        d = getattr(f, "d_px", None)
        if d is None or not d > 0:
            return False
        p = R.T @ (self.cam.point(f.px, d, self.radius, R) - x)
        return bool(p[2] - self.cam.plate_top - self.radius > above)
