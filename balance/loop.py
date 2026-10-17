"""A balance trial on the simulated machine: the host balancing, logged.

The host (host/host.py, Balance mode: camera -> filter -> policy) drives the
simulated machine (host/machine.py: firmware over the plant) on the plant's
clock (host/runner.py); the camera (balance/sensor.py) watches the plant.
The policy sees only the host's estimate, never the plant. `level` (deg,
roll and pitch) mis-levels home: an encoder zero error the host cannot see.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from host.host import Host
from host.machine import SimMachine
from host.modes import Balance, Policy
from host.runner import Runner

from .estimator import HISTORY, KFSpec
from .plant import Plant
from .sensor import CameraSpec, Sensor


@dataclass
class Trial:
    plant: Plant
    policy: Policy
    camera: CameraSpec = CameraSpec()
    kf: KFSpec = KFSpec()
    lag: float = 0.0  # s, setpoint -> pose the estimator assumes
    seed: int = 0
    events: list = field(default_factory=list)  # [(t, fn(plant))]: disturbances
    rate: float = 800.0  # Hz, host ticks
    belief: str = "command"  # the host's plate pose for reading frames (host/host.py)
    level: tuple = (0.0, 0.0)  # deg, hidden mis-level of home

    def __post_init__(self):
        if not 1 / self.rate <= self.camera.latency < HISTORY:
            raise ValueError(f"camera latency {self.camera.latency} s: the filter needs "
                             f"one host tick ({1 / self.rate} s) <= latency < {HISTORY} s")
        p = self.plant
        self.machine = SimMachine(p)
        self.machine.level(*self.level)
        self.host = Host(p.rig, self.rate, self.belief)
        self.sensor = Sensor(p, self.camera, self.seed)
        self.mode = Balance(self.policy, p.ball.k, p.ball.radius * 1e3, self.sensor.cam, self.kf, self.lag)
        self.host.mode = self.mode
        self.runner = Runner(self.host, self.machine, self.sensor, self.events)

    def run(self, duration: float, log_every: float = 0.005) -> dict:
        """Run `duration` s on; log truth, estimate, setpoint and pose."""
        p, rows = self.plant, []
        every = round(log_every / p.m.opt.timestep)
        t_end = p.t + duration
        while p.t < t_end - 1e-12:
            self.runner.step()
            if p.s % every == 0:
                b, e = p.ball_state(), self.mode.est.state()
                nan2 = np.full(2, np.nan)
                rows.append((p.t, b["pos"][:2], b["vel"][:2], e.get("pos", nan2), e.get("vel", nan2),
                             e.get("bias", nan2), self.host.setpoint.copy(), p.pose(), b["pos"][2]))
        cols = ("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "gap")
        log = {c: np.array([r[i] for r in rows]) for i, c in enumerate(cols)}
        log["frames"] = self.mode.frames
        return log
