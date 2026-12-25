"""A Balance under a point ball (host/session/modes.py), for the tests of a ball test's orders and of how a balance ends. No plant: the ball rolls on the
pose the Balance asks for."""

from __future__ import annotations

import math

import numpy as np

from control.balancer import Balancer, ControlSpec
from control.balltests import Program
from control.estimator import ball_accel
from hw.ball import BALLS
from hw.camera import Camera, Frame
from host.session.ballplay import Play
from host.session.modes import END_S, Balance

from tests.livestub import host_stub

DT = 1 / 200
BALL = BALLS["tennis"]
BUMP_MM = 13.0  # as far apart as the tennis ball's (docs/simulation.md)


class Bench:
    """A Balance on a plate that does as asked, `late` s after, under a point ball the camera sees at 120 frames/s."""

    def __init__(
        self,
        rig,
        xy=(0.0, 0.0),
        v=(0.0, 0.0),
        late: float = 0.0,
        lean=(0.0, 0.0),
        drag: float = 0.0,
        hold: float = 0.0,
        bumps: float = 0.0,
    ):
        """`lean`: the acceleration (mm/s²) the ball has on a plate at its base; `drag`: the rolling resistance (mm/s²; it also holds a ball at rest);
        `hold`: a ball at rest stays there under less than this; `bumps`: the most that an uneven ball is pushed on and held back, over each BUMP_MM."""
        self.cam = Camera(rig)
        self.law = Balancer(BALL.k, (0.0, 0.0, 60.0), 12.0, ControlSpec())
        self.law.shape(60.0, 9000.0)
        self.bal = Balance(self.law, BALL.k, BALL.radius_mm, self.cam, log=False)
        self.t, self.p, self.v = 0.0, np.array(xy, float), np.array(v, float)
        self.host = host_stub(belief=lambda t: (np.eye(3), self.cam.center.copy(), 0.0))
        self.asked = [np.zeros(6)] * (1 + round(late / DT))
        self.blind = False
        self.lean, self.drag, self.hold, self.bumps = np.array(lean, float), drag, hold, bumps
        self.track: list[tuple[float, float, float, float]] = []  # (t, x, y, speed)

    def step(self) -> None:
        self.host.setpoint = self.bal.pose(self.t, self.host)
        self.host.ticks.append((self.t, self.host.setpoint))
        self.asked.append(self.host.setpoint)
        a = ball_accel(self.asked.pop(0), BALL.k) + self.lean + self.bumps * np.sin(self.p * 2 * math.pi / BUMP_MM)
        if not self.v.any() and np.hypot(*a) <= self.hold:
            a = np.zeros(2)
        v = self.v + a * DT
        speed = float(np.hypot(*v))
        v = v * max(0.0, 1.0 - self.drag * DT / speed) if speed > 0 else v
        self.p, self.v = self.p + (self.v + v) * DT / 2, v
        self.t += DT
        if not self.blind:
            at = self.cam.center + np.array([*self.p, self.cam.plate_top + BALL.radius_mm])
            seen = self.cam.project(at, np.eye(3))
            self.bal.frame(
                Frame(self.t, self.t, seen, np.zeros(2), d_px=self.cam.diameter(at, np.eye(3), BALL.radius_mm)),
                self.host,
            )
        self.track.append((self.t, *self.p, float(np.hypot(*self.v))))

    def run(self, secs: float, until=lambda: False) -> None:
        end = self.t + secs
        while self.t < end - 1e-9 and not until():
            self.step()

    def end(self) -> float:
        """`end`, then on until the plate is level; how long that took (s)."""
        t0 = self.t
        self.bal.end()
        self.run(END_S + 3.0, lambda: self.bal.levelled)
        assert self.bal.levelled
        return self.t - t0


def played(b: Bench, p: Program) -> list[tuple]:
    """`p` played on `b` from now on; what it tells of its orders, as they come."""
    told: list[tuple] = []
    b.bal.play = Play(
        p,
        b.law,
        lambda t: told.append(("start", t)),
        lambda x, y: told.append((b.t, x, y)),
        lambda t, v: told.append(("push", t, *v)),
    )
    return told
