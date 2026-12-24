"""#1936: what a Balance on the served machine takes from the daemon's ticks: each frame's ball read on the plate of that frame's time, the filter's input the
newest of them, and no ball from a frame the plate's pose is not known for.

The daemon is tests/test_plate_pose_history.py's. The plate it moves tilts at up to 50 deg/s; a point ball rolls on it freely, seen by the product's camera model without
noise, so what the host makes of it wrong is its own."""

from __future__ import annotations

from collections import deque
from types import SimpleNamespace

import numpy as np

from control.estimator import ball_accel
from host.session.host import LAG
from host.session.modes import Balance
from hw.ball import BALLS
from hw.camera import Camera, Frame
from kin.crank import pose_rotation
from tests.test_plate_pose_history import LATE, P, Daemon, plate
from tests.waiting import wait_until

BALL = BALLS["tennis"]


class Rolling:
    """The daemon with a ball on its plate and a Balance that only looks (its law asks for no tilt)."""

    def __init__(self, rig, batch: int = 8) -> None:
        self.d = Daemon(batch=batch)
        self.cam = Camera(rig)
        home = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])
        self.bal = Balance(lambda t, est: np.zeros(6), BALL.k, BALL.radius_mm, self.cam, lag=LAG, base=home)
        self.x, self.v = np.array([20.0, -10.0]), np.zeros(2)
        self.on_way: deque[tuple[Frame, np.ndarray]] = deque()
        self.read: list[float] = []  # mm, each reading against the ball's place at the exposure
        self.sped: list[float] = []  # mm/s, the filter's speed against the ball's at each pass

    def frame(self, t: float) -> Frame:
        pose = plate(t - LAG)
        R, at = pose_rotation(*pose[3:]), self.cam.center + pose[:3]
        ball = at + R @ np.array([*self.x, self.cam.plate_top + BALL.radius_mm])
        return Frame(
            t, t + LATE, self.cam.project(ball, R), self.x.copy(), d_px=self.cam.diameter(ball, R, BALL.radius_mm)
        )

    def run(self, dur: float, blind: bool = False) -> None:
        d, host = self.d, self.d.host
        for _ in range(round(dur / P)):
            t = d.clock.now()
            if d.n % 7 == 0:  # (114 frames/s)
                self.on_way.append((self.frame(t), self.x.copy()))
            a = ball_accel(plate(t - LAG), BALL.k)
            self.x, self.v = self.x + self.v * P + a * P * P / 2, self.v + a * P
            d.tick()
            if d.n % 6 == 0:  # (133 passes/s)
                d.runner.mirror_host()
                now = d.clock.now()
                while self.on_way and self.on_way[0][0].ready <= now:
                    f, was = self.on_way.popleft()
                    self.bal.frame(f, host)
                    if self.bal.seen is not None and self.bal.seen.xy is not None:
                        self.read.append(float(np.hypot(*(self.bal.seen.xy - was))))
                self.bal.pose(now, host)
                est = self.bal.est.state()
                if est["ok"]:
                    self.sped.append(float(np.hypot(*(est["vel"] - self.v))))


def test_the_ball_is_read_on_the_plate_of_the_frames_own_time(rig_json):
    s = Rolling(rig_json)
    s.run(1.5)
    assert len(s.read) > 100 and max(s.read) < 0.1, max(s.read)


def test_the_filter_follows_a_rolling_ball_by_the_newest_setpoint(rig_json):
    """Its speed comes from the plate's tilt between two frames and over the 25 ms the last frame is old."""
    s = Rolling(rig_json)
    s.run(0.5)
    s.sped.clear()
    s.run(1.0)
    assert float(np.sqrt(np.mean(np.square(s.sped)))) < 2.0, np.percentile(s.sped, [50, 100])


class Way:
    """A way to the base that takes T s and asks for no tilt."""

    T = 0.02

    def __call__(self, t: float) -> np.ndarray:
        return np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])


def test_the_filter_changes_no_tick_it_has_read(rig_json):
    """Once at its base, it lets the pose it expects run after the newest setpoint, in place: from a copy of the tick it took last on the way, not from the
    history's own."""
    s = Rolling(rig_json)
    s.d.run(0.05)
    s.bal.approach = (Way(), s.d.clock.now())
    s.run(0.05)
    assert s.bal.approach is None and len(s.d.host.ticks) > 50
    assert all(np.array_equal(pose, plate(t)) for t, pose in s.d.host.ticks)


def test_the_filter_makes_the_same_of_the_ticks_in_whatever_batches_they_come(rig_json):
    one, other = Rolling(rig_json, batch=1), Rolling(rig_json, batch=5)
    for s in (one, other):
        s.run(1.5)
    a, b = one.bal.est.state(), other.bal.est.state()
    assert np.abs(a["pos"] - b["pos"]).max() < 0.05 and np.abs(a["vel"] - b["vel"]).max() < 2.0


def test_a_frame_of_a_time_the_plates_pose_is_not_known_for_is_not_read(rig_json):
    s = Rolling(rig_json)
    s.run(0.5)
    n, unposed = len(s.read), s.d.host.unposed
    s.d.tape = s.d.telemetry = False
    s.run(LATE)  # (the frames on their way are of times that are known)
    assert s.d.host.unposed == unposed and len(s.read) > n
    s.run(0.01)
    read, last = len(s.read), s.bal.ball
    s.run(0.2)
    assert s.d.host.unposed > unposed + 15 and len(s.read) == read and s.bal.ball is last is not None
    assert (
        s.bal.est.x is not None and s.bal.est.t == s.d.clock.now()
    )  # (the filter goes on, as over frames the camera missed)
    s.run(0.6)
    assert s.bal.est.x is None  # (LOST: forgotten)


def test_the_log_says_that_frames_had_no_pose(rig_json):
    s = Rolling(rig_json)
    host, runner, seen = s.d.host, s.d.runner, s.frame(5.0)
    host.mode = s.bal
    runner.sensor = SimpleNamespace(poll=lambda: [seen], look=lambda frames, plate: None, fault=None)
    runner.start()
    try:
        wait_until(lambda: any(what == "frames_unposed" for what, _ in s.d.rows), 2.0)
    finally:
        runner.stop()
    assert s.bal.ball is None and host.unposed > 0
