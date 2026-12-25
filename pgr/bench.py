"""A bench of my own: the Balance on a plate that follows `late` s after, under a point ball with friction, bumps, a hand; every tick's tilt kept."""
import json, math
from pathlib import Path

import numpy as np

from control.balancer import Balancer, ControlSpec
from control.balltests import program, START_S, CENTRE
from control.estimator import ball_accel
from host.session.ballplay import Play
from host.session.modes import Balance
from hw.ball import BALLS
from hw.camera import Camera, Frame
from tests.built import _built
from tests.livestub import host_stub

BALL = BALLS["tennis"]
RIG = json.loads(_built("rig.json").read_text())
RAIL = 120.0


class B:
    def __init__(self, late=0.03, drag=113.0, hold=0.0, bumps=0.0, lean=(0.0, 0.0), cone=12.0, omega=31.5, rate=5400.0, dt=1 / 200, k=None):
        self.cam = Camera(RIG)
        self.law = Balancer(BALL.k, (0.0, 0.0, 60.0), cone, ControlSpec(), lag=late)
        self.law.shape(omega, rate)
        self.bal = Balance(self.law, BALL.k, BALL.radius_mm, self.cam, lag=late, log=False)
        self.k = BALL.k if k is None else k
        self.t, self.dt, self.p, self.v = 0.0, dt, np.zeros(2), np.zeros(2)
        self.host = host_stub(belief=lambda t: (np.eye(3), self.cam.center.copy(), 0.0))
        self.real = np.zeros(6)
        self.late, self.drag, self.hold, self.bumps, self.lean = late, drag, hold, bumps, np.array(lean, float)
        self.blind, self.hand = False, False
        self.rows = []  # t, x, y, vx, vy, ax, ay (tilt told), way kind, lean of the way
        self.told = []

    def play(self, p):
        self.bal.play = Play(p, self.law, lambda t: self.told.append(("start", t)), lambda x, y: self.told.append(("to", self.t, x, y)), lambda t, v: self.told.append(("push", t, *v)))

    def step(self, dt=None):
        dt = self.dt if dt is None else dt
        self.host.setpoint = self.bal.pose(self.t, self.host)
        self.host.ticks.append((self.t, self.host.setpoint))
        n = max(1, round(dt / 0.001))
        for _ in range(n if dt > 0 else 0):  # (the plate: a first-order lag, as the Balance believes)
            h = dt / n
            self.real = self.real + (self.host.setpoint - self.real) * (1 - math.exp(-h / self.late)) if self.late > 0 else self.host.setpoint.copy()
            a = ball_accel(self.real, self.k) + self.lean + self.bumps * np.sin(self.p * 2 * math.pi / 13.0)
            if self.hand or (not self.v.any() and np.hypot(*a) <= self.hold):
                self.v = np.zeros(2)
                continue
            v = self.v + a * h
            s = float(np.hypot(*v))
            v = v * max(0.0, 1 - self.drag * h / s) if s > 0 else v
            self.p, self.v = self.p + (self.v + v) * h / 2, v
        self.t += dt
        if (r := float(np.hypot(*self.p))) > 135.0:
            self.p, self.v = self.p * 135.0 / r, np.zeros(2)
        if not self.blind and dt > 0:
            at = self.cam.center + np.array([*self.p, self.cam.plate_top + BALL.radius_mm])
            self.bal.frame(Frame(self.t, self.t, self.cam.project(at, np.eye(3)), np.zeros(2), d_px=self.cam.diameter(at, np.eye(3), BALL.radius_mm)), self.host)
        w = self.law.way
        self.rows.append((self.t, *self.p, *self.v, *self.law.a, 0.0 if w is None else 2.0 if getattr(w, "thrown", False) else 1.0, getattr(w, "_lean", 0.0)))

    def run(self, secs, until=lambda: False):
        end = self.t + secs
        while self.t < end - 1e-9 and not until():
            self.step()

    def to_run_up(self, test, seed, extra=0.0):
        """Played until the first run-up has gone on `extra` s."""
        self.play(program(test, seed))
        self.run(START_S, lambda: bool(self.told))
        self.run(6.0, lambda: self.law.way is not None and getattr(self.law.way, "thrown", False))
        self.run(extra)

    @property
    def arr(self):
        return np.array(self.rows)


def tilt(a, k=None):
    """deg of the plate for an acceleration (mm/s^2)."""
    return math.degrees(math.asin(min(1.0, a * (1 + BALL.k) / 9806.65)))
