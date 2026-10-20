"""The simulated machine with a hidden truth, driven the way the real one is (the only module of ident/ that
touches the sim stack: the estimators take logs).

`World` is the truth the host is not told: the encoders' zero error per leg (`zero`, crank rad: host/machine.py
SimMachine.set_zero) and the ball. `balance_at` runs the host's Balance mode about a base pose and returns the log
(balance/loop.py Trial.run: truth beside the host's own records); `hold_at` streams a smooth move to a setpoint and
reads the pose the plate stands at: the end-to-end check that a calibration took (residual = stands − setpoint).
Both take the calibration the host would be given (`cal`: Host.cal, the zero error it trims by).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from balance.control import Balancer, ControlSpec, pivot
from balance.loop import Trial
from balance.plant import Plant
from balance.scenarios import WARMUP, lag
from balance.sensor import CameraSpec
from host.host import Follow

SETTLE = 1.0  # s a hold is given to reach its pose before it is read


@dataclass
class World:
    ball: str = "golf"
    zero: np.ndarray = field(default_factory=lambda: np.zeros(6))  # rad per crank: the hidden encoder zero error
    seed: int = 0
    camera: CameraSpec = field(default_factory=CameraSpec)


def _trial(p: Plant, w: World, policy, base, cal, tau: float = 0.0) -> Trial:
    t = Trial(p, policy, camera=w.camera, lag=tau, seed=w.seed, base=tuple(base))
    t.machine.set_zero(w.zero)
    if cal is not None:
        t.host.cal = np.asarray(cal, float)
        t.host.trim = t.host.cal.copy()
    return t


def balance_at(w: World, base, seconds: float, cal=None, xy=(0.0, 0.0)) -> dict:
    """Balance the ball about `base` (mm, deg; the plate moved there first) for `seconds` from the ball's release
    at xy: the log of balance/loop.py Trial.run (t from the release; truth `pose`, the host's `cmd`, `pos`, `est_pos`)."""
    ctl = ControlSpec()
    p = Plant(w.ball)
    ctl = replace(ctl, tilt_max=min(ctl.tilt_max, p.tilt_cap))
    t = _trial(p, w, Balancer(p.ball.k, pivot(p), ctl), base, cal, lag(w.ball))
    t.run(t.t_base - p.t + WARMUP)
    p.place_ball(xy)
    t0 = p.t
    log = t.run(seconds)
    log["t"], log["t0"] = log["t"] - t0, t0
    return log


def hold_at(w: World, sp, cal=None, move: float = 1.0, read: float = 0.3) -> np.ndarray:
    """The pose (mm, deg) the plate stands at when the host holds setpoint sp, after a min-jerk move of `move` s."""
    sp = np.asarray(sp, float)
    s = lambda u: 0.0 if u <= 0 else 1.0 if u >= 1 else u * u * (3 - 2 * u)  # noqa: E731
    t = _trial(Plant(w.ball), w, lambda t_, e: np.zeros(6), np.zeros(6), cal)  # (the ball stays parked)
    t.host.mode = Follow(lambda u: sp * s(u / move))
    log = t.run(move + SETTLE + read)
    return log["pose"][log["t"] >= log["t"][-1] - read].mean(0)


def shake(w: World, seconds: float = 5.0, marks=None):
    """The plate moved by ident/latency.py's multisine with the marker camera watching (ident/marker.py): the Run
    (ident/log.py) the host leaves, the markers' plate-frame positions (k × 3 mm) and the camera model."""
    from host.host import Host
    from host.machine import SimMachine
    from host.rate import RATE
    from host.runner import Runner

    from . import latency
    from .log import Recorder
    from .marker import MARKS, MarkerSensor

    p = Plant(w.ball)
    machine = SimMachine(p)
    machine.set_zero(w.zero)
    host = Host(p.rig, RATE)
    host.mode = Follow(latency.excite)
    rec = Recorder().attach(host)
    sensor = MarkerSensor(p, MARKS if marks is None else marks, w.camera, w.seed)
    runner = Runner(host, machine, sensor)
    runner.advance(p.t + seconds)
    return rec.run(latency=w.camera.latency), sensor.local, sensor.cam
