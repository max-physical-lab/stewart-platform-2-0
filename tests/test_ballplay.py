"""host/session/ballplay.py: a test's orders on the host's own clock. The ball rolls on the pose the Balance asks for (a point ball, no plant)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.balltests import REST_MM, REST_S, Program, program
from control.estimator import ball_accel
from hw.ball import BALLS
from hw.camera import Camera, Frame
from host.session.ballplay import Play
from host.session.modes import Balance

from tests.livestub import host_stub

DT = 1 / 200
BALL = BALLS["tennis"]


class Bench:
    """A Balance on a plate that does as asked, `late` s after, under a point ball the camera sees at 120 frames/s."""

    def __init__(self, rig, xy=(0.0, 0.0), v=(0.0, 0.0), late: float = 0.0):
        self.cam = Camera(rig)
        self.law = Balancer(BALL.k, (0.0, 0.0, 60.0), 12.0, ControlSpec())
        self.law.shape(60.0, 9000.0)
        self.bal = Balance(self.law, BALL.k, BALL.radius_mm, self.cam, log=False)
        self.t, self.p, self.v = 0.0, np.array(xy, float), np.array(v, float)
        self.host = host_stub(belief=lambda t: (np.eye(3), self.cam.center.copy()))
        self.asked = [np.zeros(6)] * (1 + round(late / DT))
        self.blind = False
        self.track: list[tuple[float, float, float, float]] = []  # (t, x, y, speed)

    def step(self) -> None:
        self.host.setpoint = self.bal.pose(self.t, self.host)
        self.asked.append(self.host.setpoint)
        a = ball_accel(self.asked.pop(0), BALL.k)
        v = self.v + a * DT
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
        self.run(3.0, lambda: self.bal.levelled)
        assert self.bal.levelled
        return self.t - t0


def played(b: Bench, p: Program) -> list[tuple]:
    told: list[tuple] = []
    b.bal.play = Play(p, b.law, lambda t: told.append(("start", t)), lambda x, y: told.append((b.t, x, y)))
    return told


def test_the_orders_come_at_their_times_once_the_ball_has_rested_at_home(rig_json):
    b = Bench(rig_json, xy=(70.0, 0.0))
    p = program("G4", 0)
    told = played(b, p)
    b.run(6.0)
    (_, t0), *orders = told
    away = max(t for t, x, y, _ in b.track if t < t0 and math.hypot(x, y) > REST_MM)
    assert t0 - away >= REST_S - 2 * DT and t0 < 3.0, (t0, away)
    assert [o[1:] for o in orders] == [m[1:] for m in p.targets[: len(orders)]] and len(orders) >= 3
    assert max(abs(o[0] - t0 - m[0]) for o, m in zip(orders, p.targets, strict=False)) <= DT + 1e-9
    assert tuple(b.law.r) == orders[-1][1:]


def test_a_ball_that_never_comes_home_starts_nothing(rig_json):
    b = Bench(rig_json, xy=(70.0, 0.0))
    b.blind = True
    told = played(b, program("G1", 0))
    b.run(3.0)
    assert told == []


def test_the_end_stops_the_orders_and_the_meter(rig_json):
    b = Bench(rig_json)
    told = played(b, program("G5", 0))
    b.run(2.0)
    b.bal.on_sight = lambda *_: pytest.fail("a frame after the end was scored")
    n = len(told)
    b.end()
    assert n >= 2 and len(told) == n
