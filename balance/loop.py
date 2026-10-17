"""The host loop around the plant: camera frames in, pose commands out.

Each host tick (the plant's F5 rate): the estimator is advanced to now with
the input it believed held since the last tick, the policy picks the next
pose from the estimate, and the estimator learns what that pose will do to
the ball. Frames update the estimator whenever they reach the host.

The input model: the ball's acceleration on a plate at the pose the host
expects the platform to have, the command through a first-order lag `lag`
(s; 0: the command itself). The policy sees only the
estimate, never the plant.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .estimator import HISTORY, BallKF, KFSpec, ball_accel
from .plant import Plant
from .sensor import CameraSpec, Sensor

Policy = Callable[[float, dict], np.ndarray]  # (t, estimate) -> pose [mm, deg]


@dataclass
class Trial:
    plant: Plant
    policy: Policy
    camera: CameraSpec = CameraSpec()
    kf: KFSpec = KFSpec()
    lag: float = 0.0  # s, command -> pose the estimator assumes
    seed: int = 0
    events: list = field(default_factory=list)  # [(t, fn(plant))]: disturbances

    def __post_init__(self):
        if not 1 / self.plant.rate <= self.camera.latency < HISTORY:
            raise ValueError(f"camera latency {self.camera.latency} s: the filter needs "
                             f"one host tick ({1 / self.plant.rate} s) <= latency < {HISTORY} s")
        self.sensor = Sensor(self.plant, self.camera, self.seed)
        self.est = BallKF(self.plant.ball.k, self.kf)
        self.expected = np.zeros(6)  # pose the host expects (lagged command)
        self.cmd = np.zeros(6)
        self.last = 0.0
        self.events = sorted(self.events, key=lambda e: e[0])

    def _tick(self, t: float) -> None:
        dt = t - self.last
        k = self.plant.ball.k
        self.est.predict(t, ball_accel(self.expected, k))
        if self.lag > 0 and dt > 0:
            self.expected += (self.cmd - self.expected) * (1 - np.exp(-dt / self.lag))
        self.cmd = np.asarray(self.policy(t, self.est.state()), float)
        if self.lag <= 0:
            self.expected = self.cmd.copy()
        self.plant.command(self.cmd)
        self.last = t

    def run(self, duration: float, log_every: float = 0.005) -> dict:
        """Run to `duration` s; log truth, estimate, command and pose."""
        p, rows = self.plant, []
        every = round(log_every / p.m.opt.timestep)
        t_end = p.t + duration
        while p.t < t_end - 1e-12:
            while self.events and self.events[0][0] <= p.t:
                self.events.pop(0)[1](p)
            if p.host_due:
                self._tick(p.t)
            p.step()
            for f in self.sensor.update():
                if f.xy is not None:
                    self.est.correct(f.t, f.xy)
            if p.s % every == 0:
                b, e = p.ball_state(), self.est.state()
                nan2 = np.full(2, np.nan)
                rows.append((p.t, b["pos"][:2], b["vel"][:2], e.get("pos", nan2), e.get("vel", nan2),
                             e.get("bias", nan2), self.cmd.copy(), p.pose(), b["pos"][2]))
        cols = ("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "gap")
        log = {c: np.array([r[i] for r in rows]) for i, c in enumerate(cols)}
        log["frames"] = self.sensor.frames
        return log
