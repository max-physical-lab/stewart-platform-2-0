"""A light stand-in for the plant, for exploring only (every count in REVIEW.md that is not marked "lite" is the full simulator's): the host's own
Balance, filter, law, gate and camera model, over a plate that follows its command with the fitted first-order lag and a ball that rolls on it with
the catalog's breakaway and rolling resistance (plant/rolling.py's two slopes, without its bristle). No legs, no drives, no MuJoCo.

`python review-scripts/lite.py` compares it with the full simulator's kept runs."""

from __future__ import annotations

import math
from collections import deque
from types import SimpleNamespace

import numpy as np

from control.estimator import HISTORY, ball_accel
from core.rig import rig_of
from core.units import G_MM
from host.session.host import LAG
from hw.camera import Camera, CameraSpec, Frame, camera_fps
from kin.crank import pose_rotation

DT = 1 / 800
V_STICK = 10.0  # mm/s (plant/rolling.py)


class LiteHost:
    def __init__(self, home, center):
        self.setpoint, self.center, self.rate = np.asarray(home, float).copy(), center, 800.0
        self.ticks = deque([(0.0, self.setpoint)])

    def belief(self, t):
        out = self.ticks[0][1]
        for ti, v in self.ticks:
            if ti > t - LAG - 1e-12:
                break
            out = v
        return pose_rotation(*out[3:]), self.center + out[:3]

    def keep(self, t, pose):
        self.setpoint = pose.copy()
        self.ticks.append((t, self.setpoint))
        while len(self.ticks) > 1 and self.ticks[1][0] < t - HISTORY:
            self.ticks.popleft()


class LitePlant:
    lite = True

    def __init__(self, ball, home, spec: CameraSpec, seed: int, tau: float, level=(0.0, 0.0)):
        self.rig = rig_of()
        self.ball, self.home, self.tau = ball, np.asarray(home, float), tau
        self.cam = Camera(self.rig)
        self.center = np.asarray(self.rig["platform"]["center"], float)
        self.plate_top = self.cam.plate_top
        self.level = np.array([0, 0, 0, *level, 0], float)
        self.t, self.actual = 0.0, self.home.copy()
        self.x, self.v, self.stuck, self.placed = np.zeros(2), np.zeros(2), True, False
        self.push = np.zeros(3)
        self.spec, self.rng, self.rng_d = spec, np.random.default_rng(seed), np.random.default_rng([seed, 1])
        self.next, self.queue, self.fell = 0.0, deque(), False

    def plate_frame(self):
        return pose_rotation(*(self.actual + self.level)[3:]), None

    def ball_state(self):
        return {"pos": np.array([*self.x, -100.0 if self.fell else 0.0]), "vel": np.array([*self.v, 0.0])}

    def place_ball(self, xy):
        self.x, self.v, self.stuck, self.placed, self.fell = np.asarray(xy, float).copy(), np.zeros(2), True, True, False

    def kick(self, dv):
        self.v = self.v + np.asarray(dv, float)[:2]
        self.stuck = False

    def tick(self, cmd):
        """One host tick on: the plate follows `cmd`, the ball rolls."""
        n, h = 4, DT / 4
        b = self.ball
        for _ in range(n):
            self.actual = self.actual + (cmd - self.actual) * (1 - math.exp(-h / self.tau))
            if self.placed and not self.fell:
                pose = self.actual + self.level
                a = ball_accel(pose, b.k)
                if self.push.any():
                    a = a + (pose_rotation(*pose[3:]).T @ self.push)[:2] / (b.mass * (1 + b.k)) * 1e3
                g = G_MM / (1 + b.k)
                if self.stuck and math.hypot(*a) > g * b.breakaway / b.radius:
                    self.stuck = False
                if not self.stuck:
                    fk = g * b.roll / b.radius
                    s = math.hypot(*self.v)
                    d = self.v / s if s > 1e-6 else a / max(math.hypot(*a), 1e-9)
                    v = self.v + (a - fk * d) * h
                    if s > 1e-6 and v @ self.v < 0 or (s < V_STICK and math.hypot(*v) < s):
                        self.v, self.stuck = np.zeros(2), True
                    else:
                        self.x = self.x + (self.v + v) / 2 * h
                        self.v = v
                if math.hypot(*self.x) > 146:
                    self.fell = True
        self.t += DT

    def frames(self):
        out = []
        if self.t >= self.next - 1e-9:
            t, self.next = self.t, self.next + 1 / self.spec.fps
            px = d_px = None
            if self.placed and not self.fell:
                pose = self.actual + self.level
                R = pose_rotation(*pose[3:])
                c = self.center + pose[:3] + R @ np.array([*self.x, self.plate_top + self.ball.radius_mm])
                px = self.cam.project(c, R)
                d_px = self.cam.diameter(c, R, self.ball.radius_mm, px) + self.rng_d.normal(0, self.spec.noise_d_px)
                px = px + self.rng.normal(0, self.spec.noise_px, 2)
            self.queue.append(Frame(t, t + self.spec.latency, px, self.x.copy(), d_px=d_px))
        while self.queue and self.queue[0].ready <= self.t + 1e-9:
            out.append(self.queue.popleft())
        return out


class LiteTrial:
    lite = True

    def __init__(self, plant, mode, host):
        self.plant, self.mode, self.host = plant, mode, host
        self.events, on_tick = [], []
        self.runner = SimpleNamespace(at=self._at, on_tick=on_tick)

    def _at(self, t, fn):
        self.events.append((t, fn))
        self.events.sort(key=lambda e: e[0])

    def advance(self, duration: float) -> dict:
        p, rows, nan2 = self.plant, [], np.full(2, np.nan)
        for i in range(round(duration / DT)):
            while self.events and self.events[0][0] <= p.t + 1e-9:
                self.events.pop(0)[1](p)
            for fn in self.runner.on_tick:
                fn(p)
            self.host.keep(p.t, np.asarray(self.mode.pose(p.t, self.host), float))
            p.tick(self.host.setpoint)
            for f in p.frames():
                self.mode.frame(f, self.host)
            if i % 4 == 3:
                e = self.mode.est.state()
                b = p.ball_state()
                rows.append((p.t, b["pos"][:2], b["vel"][:2], e.get("pos", nan2), e.get("vel", nan2), e.get("bias", nan2), self.host.setpoint.copy(), p.actual.copy(), b["pos"][2]))
        cols = ("t", "pos", "vel", "est_pos", "est_vel", "bias", "cmd", "pose", "gap")
        return {c: np.array([r[i] for r in rows]) for i, c in enumerate(cols)}


def fps() -> float:
    return camera_fps(rig_of())
