"""host/session/ballplay.py and the end of a Balance (host/session/modes.py `end`): a test's orders on the host's own clock, and a ball put down at rest on
a level plate whatever it was doing (#1923). The ball rolls on the pose the Balance asks for (a point ball, no plant)."""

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
from host.session.modes import END_S, Balance

from tests.livestub import host_stub

DT = 1 / 200
BALL = BALLS["tennis"]


class Bench:
    """A Balance on a plate that does as asked, `late` s after, under a point ball the camera sees at 120 frames/s."""

    def __init__(self, rig, xy=(0.0, 0.0), v=(0.0, 0.0), late: float = 0.0, lean=(0.0, 0.0), drag: float = 0.0):
        """`lean`: the acceleration (mm/s²) the ball has on a plate at its base; `drag`: the rolling resistance (mm/s²; it also holds a ball at rest)."""
        self.cam = Camera(rig)
        self.law = Balancer(BALL.k, (0.0, 0.0, 60.0), 12.0, ControlSpec())
        self.law.shape(60.0, 9000.0)
        self.bal = Balance(self.law, BALL.k, BALL.radius_mm, self.cam, log=False)
        self.t, self.p, self.v = 0.0, np.array(xy, float), np.array(v, float)
        self.host = host_stub(belief=lambda t: (np.eye(3), self.cam.center.copy()))
        self.asked = [np.zeros(6)] * (1 + round(late / DT))
        self.blind = False
        self.lean, self.drag = np.array(lean, float), drag
        self.track: list[tuple[float, float, float, float]] = []  # (t, x, y, speed)

    def step(self) -> None:
        self.host.setpoint = self.bal.pose(self.t, self.host)
        self.asked.append(self.host.setpoint)
        a = ball_accel(self.asked.pop(0), BALL.k) + self.lean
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


@pytest.mark.parametrize("late", [0.0, 0.04], ids=["prompt", "40 ms late"])
@pytest.mark.parametrize("v", [(0.0, 0.0), (150.0, 0.0), (-120.0, 200.0)], ids=["at rest", "outward", "across"])
def test_an_ended_balance_leaves_the_ball_at_rest_near_the_middle(rig_json, v, late):
    b = Bench(rig_json, late=late, drag=113.0)
    b.law.set_target((60.0, 0.0))
    b.run(2.0)
    b.v = np.array(v)
    took = b.end()
    b.run(2.0)
    r, speed = float(np.hypot(*b.p)), b.track[-1][3]
    assert took <= END_S and r <= 2 * REST_MM and speed == 0.0, (took, r, speed)


def test_level_at_once_would_have_rolled_it_off(rig_json):
    """The test above can fail: the ball of `outward` on a plate let go level at the clock."""
    b = Bench(rig_json, drag=113.0)
    b.law.set_target((60.0, 0.0))
    b.run(2.0)
    b.v = np.array([150.0, 0.0])
    b.bal.end()
    b.bal.end_by, b.bal.lean = b.t, np.zeros(2)  # (no wait)
    b.run(2.0)
    assert float(np.hypot(*b.p)) > 140.0


def test_an_unseen_ball_is_not_waited_for(rig_json):
    b = Bench(rig_json)
    b.law.set_target((60.0, 0.0))
    b.run(0.4)
    b.blind = True
    assert b.end() < 2.0


def test_the_wait_for_the_ball_is_bounded(rig_json, monkeypatch):
    b = Bench(rig_json)
    monkeypatch.setattr(Balancer, "coast", lambda self, est: (np.zeros(2), np.array([99.0, 0.0])))
    b.run(1.0)
    assert END_S <= b.end() <= END_S + 1.5


def test_the_end_stops_the_orders_and_the_meter(rig_json):
    b = Bench(rig_json)
    told = played(b, program("G5", 0))
    b.run(2.0)
    b.bal.on_sight = lambda *_: pytest.fail("a frame after the end was scored")
    n = len(told)
    b.end()
    assert n >= 2 and len(told) == n


@pytest.mark.parametrize("late", [0.0, 0.02])
def test_the_coast_says_where_a_plate_let_go_leaves_the_ball(rig_json, late):
    b = Bench(rig_json, xy=(50.0, -20.0), late=late)
    b.run(0.25)
    b.law.lag = late
    a = float(np.hypot(*b.law.a))
    takes = (
        late + 1 / b.law.omega + float(np.hypot(*b.law.x1)) / b.law.w_level
    )  # s until the plate is there: from then on the ball rolls on as it does
    assert a > 400.0  # (a tilt worth the name)
    pos, vel = b.law.coast({"ok": True, "pos": b.p.copy(), "vel": b.v.copy()})
    b.bal.end()
    b.bal.end_by = t0 = b.t
    b.bal.lean = np.zeros(2)
    b.run(3.0, lambda: b.bal.levelled)
    b.run(late)
    assert np.hypot(*(b.v - vel)) < 4.0 and np.hypot(*(b.p - (pos + vel * (b.t - t0 - takes)))) < 2.0


LEAN = np.array([120.0, -90.0])  # mm/s² a ball feels on the plate's base: 1.4 deg off level (REAL 12-24: 0.7 to 1.8)


@pytest.mark.parametrize("learns", [True, False], ids=["learnt", "the base alone rolls it off"])
def test_the_ball_stays_on_a_plate_whose_base_is_not_level(rig_json, learns):
    b = Bench(rig_json, lean=LEAN, drag=113.0)
    told = played(b, program("G2", 0))
    b.run(14.0)
    assert len(told) >= 4
    if not learns:
        b.bal.lean = np.zeros(2)
    b.end()
    b.run(6.0)
    r = float(np.hypot(*b.p))
    assert (r <= 2 * REST_MM and b.track[-1][3] == 0.0) if learns else r > 140.0, (r, b.track[-1])


def test_a_plate_that_lost_its_ball_rests_at_the_level_the_ball_had_shown(rig_json):
    b = Bench(rig_json, lean=LEAN, drag=113.0)
    b.run(1.0)
    b.p = np.array([400.0, 0.0])  # (taken away)
    b.blind = True
    before = b.bal.lean.copy()
    b.run(3.0)
    assert np.hypot(*(b.bal.lean - before)) < 60.0 and np.hypot(*(b.law.a + b.bal.lean)) < 1.0 < np.hypot(*b.law.a)


def test_what_is_learnt_of_the_level_is_bounded_by_what_the_filter_believes(rig_json):
    b = Bench(rig_json, lean=(600.0, 450.0))  # (7 deg off: a base no calibration leaves)
    b.run(12.0)
    assert np.hypot(*b.law.a) > 700.0 and np.hypot(*b.p) < REST_MM, "the ball is held there"
    x, y = b.bal.lean
    assert math.hypot(x, y) == pytest.approx(b.bal.kf.b0) and x > y > 0


@pytest.mark.parametrize("held_s", [1.0, 1.5])
def test_a_ball_held_for_a_moment_does_not_teach_the_plate_a_level_it_has_not(rig_json, held_s):
    """A hand holds the ball 30 mm out: the law tilts the plate to its cap against it, and the filter reads all of that tilt as a base that leans."""
    b = Bench(rig_json, drag=113.0)
    b.run(3.0)
    until = b.t + held_s
    while b.t < until:
        b.p, b.v = np.array([30.0, 0.0]), np.zeros(2)
        b.step()
    n = len(b.track)
    b.run(1.0)
    assert max(math.hypot(x, y) for _, x, y, _ in b.track[n:]) < 140.0, "the law has it back before the end"
    b.end()
    b.run(4.0)
    r, speed = float(np.hypot(*b.p)), b.track[-1][3]
    assert r <= 2 * REST_MM and speed == 0.0, (r, speed, b.bal.lean)


@pytest.mark.parametrize("seen_s", [0.4, 0.8])
def test_a_ball_seen_only_for_a_moment_is_not_left_on_the_level_of_the_base(rig_json, seen_s):
    """The page leaves soon after the ball came: what it has shown of the plate counts for little beside the base's own level, which is 2.4 deg off."""
    b = Bench(rig_json, xy=(60.0, 0.0), lean=(237.0, 178.0), drag=113.0)
    b.run(seen_s)
    took = b.end()
    b.run(5.0)
    r, speed = float(np.hypot(*b.p)), b.track[-1][3]
    assert took <= END_S + 1.5 and r <= 2 * REST_MM and speed == 0.0, (took, r, speed, b.bal.lean)
