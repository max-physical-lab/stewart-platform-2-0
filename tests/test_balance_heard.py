"""#1936: what a Balance on the served machine takes from the daemon's ticks: each frame's ball read on the plate of that frame's time, the filter's input the
newest of them. Where no tick tells the pose, the ball is read on what was asked of the daemon since, and the filter is told how far off that may be.

The daemon is tests/test_plate_pose_history.py's. The plate it moves tilts at up to 50 deg/s; a point ball rolls on it freely, seen by the product's camera model without
noise, so what the host makes of it wrong is its own."""

from __future__ import annotations

import math
import random
from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.estimator import ball_accel
from host.session import heard
from host.session.host import LAG
from host.session.modes import LOST, Balance
from hw.ball import BALLS
from hw.camera import Camera, Frame
from kin.crank import pose_rotation
from tests.test_plate_pose_history import LATE, STRIDE, P, Daemon, plate
from tests.waiting import wait_until

BALL = BALLS["tennis"]
LEVEL = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])  # where the plate stands as it is asked nothing


class Rolling:
    """The daemon with a ball on its plate and a Balance that only looks. The daemon was asked for the way the plate goes; from `stands` (s) on the plate
    does not go it any more."""

    def __init__(self, rig, batch: int = 8, law=None) -> None:
        self.d, self.stands = Daemon(batch=batch, move=self.plate), math.inf
        self.cam = Camera(rig)
        self.bal = Balance(law or (lambda t, est: np.zeros(6)), BALL.k, BALL.radius_mm, self.cam, lag=LAG, base=LEVEL)
        self.x, self.v = np.array([20.0, -10.0]), np.zeros(2)
        self.on_way: deque[tuple[Frame, np.ndarray]] = deque()
        correct = self.bal.est.correct

        def told(t: float, xy: np.ndarray, blur: float = 0.0) -> None:
            self.blur.append(math.sqrt(blur))
            correct(t, xy, blur)

        self.bal.est.correct = told  # type: ignore[method-assign] — what the filter is told is noted on its way
        self.read: list[float] = []  # mm, each reading against the ball's place at the exposure
        self.blur: list[float] = []  # mm, as far off as the filter was told each may be
        self.sped: list[float] = []  # mm/s, the filter's speed against the ball's at each pass

    def plate(self, t: float) -> np.ndarray:
        return plate(min(t, self.stands))

    def asks(self, now: float, pose: np.ndarray) -> np.ndarray:
        """What the daemon is asked for at `now`, and then for a pass (6 ticks), when the balance wants `pose`."""
        return plate(now + 3 * P + 2 / heard.STREAM_OMEGA)

    def frame(self, t: float) -> Frame:
        pose = self.plate(t - LAG)
        R, at = pose_rotation(*pose[3:]), self.cam.center + pose[:3]
        ball = at + R @ np.array([*self.x, self.cam.plate_top + BALL.radius_mm])
        return Frame(
            t, t + LATE, self.cam.project(ball, R), self.x.copy(), d_px=self.cam.diameter(ball, R, BALL.radius_mm)
        )

    def silent(self) -> None:
        self.d.tape = self.d.telemetry = False
        for kept in (self.read, self.blur, self.sped):
            kept.clear()

    def run(self, dur: float) -> None:
        d, host = self.d, self.d.host
        for _ in range(round(dur / P)):
            t = d.clock.now()
            if d.n % 7 == 0:  # (114 frames/s)
                self.on_way.append((self.frame(t), self.x.copy()))
            a = ball_accel(self.plate(t - LAG), BALL.k)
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
                heard.ask(host.asked, now, list(self.asks(now, self.bal.pose(now, host))))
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
    s = Rolling(rig_json, batch=1)  # (so that the pose it takes there is a tick, not one worked out)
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


def test_with_no_word_of_the_ticks_the_ball_is_followed_by_what_was_asked(rig_json):
    s = Rolling(rig_json)
    s.run(0.7)  # (it knows the ball by then)
    s.silent()
    s.run(0.3)
    assert len(s.read) > 30 and max(s.read) < 0.2, max(s.read)  # (asked every 6th tick)
    assert float(np.sqrt(np.mean(np.square(s.sped)))) < 3.0, np.percentile(s.sped, [50, 100])


@pytest.mark.parametrize("known", ["both streams", "one tick"])
@pytest.mark.parametrize("follows", [True, False], ids=["the plate goes as asked", "the plate stands"])
def test_the_filter_is_told_how_far_off_a_reading_may_be_where_no_tick_tells_the_pose(rig_json, follows, known):
    s = Rolling(rig_json)
    if known == "one tick":
        s.d.tape = False
        s.run(18 * P)
        s.silent()
        s.run(LATE + LAG)  # (those on their way are of times before that tick)
        assert len(s.d.host.ticks) == 1
    else:
        s.run(0.5)
        assert max(s.blur) == 0.0
    unposed = s.d.host.unposed
    s.silent()
    if not follows:
        s.stands = s.d.clock.now()
    s.run(0.3)
    off, blur = np.array(s.read), np.array(s.blur)
    # (0.1 mm: the filter and the way it was worked out; a plate that stands while what is asked comes back is a little farther off than what is asked)
    assert len(off) == len(blur) > 30 and (off <= blur + (0.2 if follows else 0.5)).all(), (off - blur).max()
    of_ticks = int((blur == 0).sum())
    assert of_ticks <= 5 and (blur[:of_ticks] == 0).all()  # (those on their way were of times that are known)
    # (with one tick the first frame that is read is among them, and the gate takes no ball from the first it is in)
    assert s.d.host.unposed - unposed == (known == "one tick") + len(blur) - of_ticks
    assert follows or off.max() > 1.0


def test_a_ball_seen_in_a_hole_between_two_ticks_is_read_as_well_as_the_filter_is_told(rig_json):
    """No tape, and 70 % of the telemetry lost: holes of 40 to 200 ms, in which the tilt turns round."""
    s, rnd = Rolling(rig_json), random.Random(1)
    s.run(0.4)
    s.silent()
    for _ in range(80):
        s.d.telemetry = rnd.random() >= 0.7
        s.run(STRIDE * P)
    off, blur = np.array(s.read), np.array(s.blur)
    assert len(off) == len(blur) > 150 and (off <= blur + 0.2).all() and off.max() < 0.3, (
        off.max(),
        (off - blur).max(),
    )


def test_a_frame_from_before_the_first_tick_is_not_read_and_the_filter_goes_on_without_it(rig_json):
    s = Rolling(rig_json)
    s.run(0.5)
    s.d.timed = False  # the link time is lost: no tick is known
    s.run(0.03)
    s.read.clear()
    last, unposed = s.bal.ball, s.d.host.unposed
    s.run(0.2)
    assert last is not None and s.d.host.unposed > unposed + 15 and not s.read and s.bal.ball is last
    assert s.bal.est.x is not None and s.bal.est.t > s.d.clock.now() - 6 * P
    s.run(last[0] + LOST - s.d.clock.now() - P)
    assert s.bal.est.x is not None
    s.run(8 * P)  # the first pass after the last usable exposure expires
    assert s.bal.est.x is None
    s.run(0.6)
    assert s.bal.est.x is None  # (LOST: forgotten)


@pytest.mark.parametrize("ticks", [False, True], ids=["none known", "the last long ago"])
def test_the_log_says_that_no_tick_told_a_frames_pose_and_how_far_the_nearest_was(monkeypatch, rig_json, ticks):
    s = Rolling(rig_json)
    host, runner = s.d.host, s.d.runner
    if ticks:
        s.run(0.1)
        s.silent()
        s.run(0.1)
    seen, age = s.frame(s.d.clock.now()), s.d.clock.now() - LAG - host.ticks[-1][0] if ticks else None
    host.mode, host.unposed, host.unposed_s = s.bal, 0, 1.0  # (the age is another frame's)
    runner.sensor = SimpleNamespace(poll=lambda: [seen], look=lambda frames, plate: None, fault=None)
    # the loop here only mirrors and reads frames: a start's Hold would take the balance's place, and a target sent would be a pose to read one against
    for order in ("hold", "step"):
        monkeypatch.setattr(runner.orders, order, lambda *_: None)
    runner.start()
    try:
        wait_until(lambda: any(what == "frames_unposed" for what, _ in s.d.rows), 2.0)
    finally:
        runner.stop()
    row = next(row for what, row in s.d.rows if what == "frames_unposed")
    assert row["age_ms"] == (None if age is None else pytest.approx(age * 1e3, abs=0.06)) and row["new"] > 0
    assert (s.bal.ball is not None) == ticks and host.unposed > 0


class Held(Rolling):
    """The ball under the product's law, on a plate that follows what the law asks as the daemon's filter does (a critically damped one)."""

    def __init__(self, rig) -> None:
        self.way, self.speed, self.asked = [LEVEL], np.zeros(6), LEVEL
        law = Balancer(BALL.k, (0.0, 0.0, 60.0), 12.0, ControlSpec())
        law.shape(60.0, 9000.0)
        super().__init__(rig, law=law)
        self.x = np.array([60.0, -40.0])

    def plate(self, t: float) -> np.ndarray:
        n = round((t - 5.0) / P)  # (the ticks so far, from the daemon's first)
        while len(self.way) <= n:
            w = heard.STREAM_OMEGA
            self.speed = self.speed + (w * w * (self.asked - self.way[-1]) - 2 * w * self.speed) * P
            self.way.append(self.way[-1] + self.speed * P)
        return self.way[max(n, 0)]

    def asks(self, now: float, pose: np.ndarray) -> np.ndarray:
        self.asked = np.asarray(pose, float)
        return self.asked


@pytest.mark.parametrize("lost", [0.0, 0.7, 1.0])
def test_a_ball_is_held_where_no_tape_comes_and_the_telemetry_is_lost(rig_json, lost):
    s, rnd = Held(rig_json), random.Random(1)
    s.run(0.1)
    s.d.tape = False
    far = []
    for _ in range(round(4.0 / (STRIDE * P))):
        s.d.telemetry = rnd.random() >= lost
        s.run(STRIDE * P)
        far.append(float(np.hypot(*s.x)))
    assert max(far) < 80 and max(far[100:]) < 1
