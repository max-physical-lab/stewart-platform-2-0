"""Balance: the host keeps a ball on the plate (camera -> filter -> balancer).

Each tick the estimator (control/estimator.py) is advanced to now with the
input it believed held since the last tick, the policy (control/balancer.py
Balancer, or any (t, estimate) -> pose) picks the next pose from the
estimate, and the estimator learns what that pose will do to the ball.
Frames update the estimator whenever they reach the host: the ball's pixel
read back onto the plate through the host's belief of the plate pose at the
exposure (host/session/host.py belief; hw/camera.py backproject).

The input model: the ball's acceleration on a plate at the pose the host
expects the platform to have, the setpoint through a first-order lag `lag`
(s; 0: the setpoint itself). The policy sees only the estimate. A ball no
frame has seen for LOST s is forgotten (taken away, fallen off, hidden):
the estimate starts over at the next sighting, the policy has none until
then (control/balancer.py: it levels the plate). A ball seen in the air
(AIR_MM above the plate, from its apparent diameter) is not on the plate:
its sighting is kept (the camera saw it) but not read onto the plate.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Callable

import numpy as np

from hw.camera import Camera
from control.estimator import BallKF, KFSpec, ball_accel
from host.session.modectx import KF

Policy = Callable[[float, dict], np.ndarray]  # (t, estimate) -> pose [mm, deg]
LOST = 0.5  # s without a sighting
SEEN = 0.1  # s: the ball is "seen now" when a frame this recent had it (a trial's samples, `sighting`)
AIR_MM = 10.0  # a sighting this far above the plate (its apparent diameter's distance; σ 1.5–1.9 mm per px of
# diameter noise) is a ball in the air: read onto the plate it was a phantom 140 mm out that tilted the plate to
# its cap under a throw still 2.4 m up (Pitcher, process 273).


class Balance:
    def __init__(
        self, policy: Policy, k: float, radius_mm: float, camera: Camera, kf: KFSpec = KF, lag: float = 0.0, log: bool = True, base=None, approach=None
    ):
        """`base`: the pose it balances about (the live machine: home); `approach`
        (plan, t0): a planned move there first (host/rules/plan.py), from host time t0."""
        self.policy, self.k, self.radius, self.cam, self.lag, self.log = policy, k, radius_mm, camera, lag, log
        self.base = np.zeros(6) if base is None else np.asarray(base, float)
        self.approach = approach
        self.kf = kf
        self.est = BallKF(k, kf)
        self.expected = np.zeros(6)  # pose the host expects (lagged setpoint)
        self.last = None
        self.frames = []  # every frame that reached the host, with its reading (if log)
        self.seen = None  # the last of them

    def pose(self, t: float, host) -> np.ndarray:
        if self.approach is not None:  # going to base first: the filter runs (the camera reads), nothing is balanced
            plan, t0 = self.approach
            if t - t0 < plan.T:
                self.expected, self.last = host.setpoint.copy(), t
                self._advance(t)
                return plan(t - t0)
            self.approach = None
        dt = 0.0 if self.last is None else t - self.last
        if self.lag <= 0:
            self.expected = host.setpoint.copy()  # what the host sent last tick
        self._advance(t)
        if self.lag > 0 and dt > 0:
            self.expected += (host.setpoint - self.expected) * (1 - np.exp(-dt / self.lag))
        self.last = t
        if self.est.x is not None and t - self.est.seen > LOST:
            self.est = BallKF(self.k, self.kf)  # forgotten
        see = getattr(self.policy, "see", None)  # (c) a policy from outside may read the encoders; most have none
        if see is not None:
            see(host.reads(t, self.base))
        return self.base + np.asarray(self.policy(t, self.est.state()), float)  # a translation: tilts add as they are

    def _advance(self, t: float) -> None:
        """The filter to the tick's time t. A frame polled inside a tick can have been exposed after the tick took
        its time (the camera reads on its own thread): the filter is then past t already and stays there."""
        self.est.predict(max(t, self.est.t), ball_accel(self.expected, self.k))

    def sighting(self, t: float) -> tuple[bool, np.ndarray | None, np.ndarray | None]:
        """What a trial's meter samples (host/safety/trialmeter.py): (the ball seen now, its estimated position [x, y] mm on the plate
        or None, that position's offset from where the policy rests the ball: its `goal`, else the centre)."""
        x = self.est.x
        if x is None:
            return False, None, None
        goal = getattr(self.policy, "goal", None)
        return t - self.est.seen <= SEEN, x[:, 0].copy(), x[:, 0] - (0.0 if goal is None else goal(t))

    def frame(self, f, host) -> None:
        """A frame (plant/sensor.py Frame): read, filtered, kept with its reading.
        A frame can be ahead of the filter: while the machine is not on (stopped,
        a fault, off) or the pose is lost the host asks for no pose, so nothing
        predicted; the filter goes on to it with the host's setpoint (not on:
        the pose the encoders read; lost: the last one there was).
        (host/session/host.py `frame` has clamped a stamp later than the arrival.)"""
        if f.t > self.est.t:
            self.est.predict(f.t, ball_accel(host.setpoint, self.k))
        if f.px is not None:
            R, x = host.belief(f.t)
            if not self.aloft(f, R, x):
                f = replace(f, xy=self.cam.backproject(f.px, R, x, self.radius)[:2])
                self.est.correct(f.t, f.xy)
        self.seen = f
        if self.log:
            self.frames.append(f)

    def aloft(self, f, R: np.ndarray, x: np.ndarray, above: float = AIR_MM) -> bool:
        """The sighting is of a ball more than `above` mm above the plate (plate pose R, x); False
        without an apparent diameter to tell."""
        d = f.d_px
        if d is None or not d > 0:
            return False
        p = R.T @ (self.cam.point(f.px, d, self.radius, R) - x)
        return bool(p[2] - self.cam.plate_top - self.radius > above)
