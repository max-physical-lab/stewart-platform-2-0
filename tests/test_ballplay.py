"""host/session/ballplay.py and the end of a Balance (host/session/modes.py `end`): a test's orders on the host's own clock, and a ball put down at rest on
a level plate whatever it was doing (#1923). The ball rolls on the pose the Balance asks for (a point ball, no plant) unless the test says so."""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from control import reference
from control.balancer import Balancer, ControlSpec
from control.balltests import (
    BACK_MM,
    BACK_S,
    CENTRE,
    LEVELS,
    PUSH_AT_S,
    PUSH_EVERY_S,
    PUSH_WAIT_S,
    REST_MM,
    REST_S,
    START_S,
    Follow,
    Program,
    program,
)
from control.estimator import BallKF, ball_accel
from control.pointplan import LET_GO_MM
from evals import scenarios
from hw.ball import BALLS
from hw.ballsample import resolve
from hw.camera import Camera, Frame
from host.session.ballplay import Play, check
from host.session.modes import END_S, Balance

from tests.estimates import no_ball
from tests.livestub import host_stub

DT = 1 / 200
BUMP_MM = 13.0  # as far apart as the tennis ball's (docs/simulation.md)
BALL = BALLS["tennis"]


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
    told: list[tuple] = []
    b.bal.play = Play(
        p,
        b.law,
        lambda t: told.append(("start", t)),
        lambda x, y: told.append((b.t, x, y)),
        lambda t, v: told.append(("push", t, *v)),
    )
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


def test_a_path_begins_when_the_ball_has_rested_at_home_and_the_ball_follows_it_home_again(rig_json):
    b = Bench(rig_json, xy=(70.0, 0.0))
    p = program("F3", 0)
    assert p.path is not None
    told = played(b, p)
    b.run(10.0, lambda: bool(told))
    assert b.law.path is p.path and len(told) == 1 and 0.5 < (t0 := told[0][1]) < 3.0
    b.run(p.secs + 0.1)
    t, *xy, _ = np.array([row for row in b.track if row[0] >= t0]).T
    off = np.hypot(*(np.array(xy).T - p.path.at(t - t0)[0]).T)
    assert off[t > t0 + 1.0].max() < 5.0 and told == [("start", t0)]
    assert b.law.path is None and off[-1] < 2.0


def test_a_push_off_the_path_is_told_as_the_ball_leaves_it_and_the_law_brings_it_back(rig_json):
    b = Bench(rig_json)
    test = next(f"F{n}" for n, x in enumerate(LEVELS["F"], 1) if isinstance(x, Follow) and x.do == "push")
    p = program(test, 0)
    assert p.path is not None
    told = played(b, p)
    b.run(START_S, lambda: bool(told))
    b.run(p.secs + 0.1)
    (_, t0), *pushes = told
    assert [x[0] for x in pushes] == ["push"] * len(p.path.kicks) and len(pushes) >= 3
    track = np.array([row for row in b.track if row[0] >= t0])
    off = track[:, 1:3] - p.path.at(track[:, 0] - t0, kicked=False)[0]
    for (_, at, *v), k in zip(pushes, p.path.kicks, strict=True):
        assert v == [k.vx, k.vy] and 0 <= at - t0 - k.at <= DT + 1e-9
        now = int(np.argmax(track[:, 0] >= at))
        gone = (off[now + 5] - off[now]) / (5 * DT)
        assert gone @ v / math.hypot(*v) == pytest.approx(math.hypot(*v), rel=0.2)
        assert np.hypot(*off[now + round(BACK_S / DT) : now + round(2.0 / DT)].T).max() < BACK_MM


def test_a_push_off_the_path_is_told_once_at_its_time_whether_a_tick_comes_late_or_the_ball_is_lost():
    test = next(f"F{n}" for n, x in enumerate(LEVELS["F"], 1) if isinstance(x, Follow) and x.do == "push")
    p = program(test, 0)
    assert p.path is not None
    kicks = p.path.kicks
    law: Any = SimpleNamespace(set_path=lambda path, t: None)
    told: list[tuple] = []
    play = Play(p, law, lambda t: None, lambda x, y: None, lambda t, v: told.append((t, *v)))
    at_home = {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2)}
    play.tick(0.0, at_home)
    play.tick(REST_S, at_home)
    first, second, third = (REST_S + k.at for k in kicks[:3])
    play.tick(first - 0.001, at_home)
    assert told == []
    play.tick(first + 0.08, at_home)  # (the tick before it was 81 ms ago)
    play.tick(first + 0.081, at_home)
    for t in (second - 0.001, second + 0.001, second + 0.002):
        play.tick(t, {"ok": False})
    play.tick(third + 0.001, at_home)
    assert told == [
        (t, k.vx, k.vy) for t, k in zip((first + 0.08, second + 0.001, third + 0.001), kicks[:3], strict=True)
    ]


@pytest.mark.parametrize("cut", ["not", "a target", "the end", "the ball lost", "the ball on the far side"])
@pytest.mark.parametrize("do", ["back", "stop", "change", "push", "the fastest"])
def test_the_plate_is_told_nothing_past_the_laws_bounds_however_a_path_is_cut(rig_json, do, cut):
    """Cut in the middle of the first handling, where the path asks the most; `the fastest` asks for more than the law's rate all the way."""
    follows = {f"F{n}": x for n, x in enumerate(LEVELS["F"], 1) if isinstance(x, Follow)}
    test = list(follows)[-1] if do == "the fastest" else next(t for t, x in follows.items() if x.do == do)
    b = Bench(rig_json, drag=113.0)
    b.law.cone, b.law.a_cap = 21.0, b.law.a_cap * math.sin(math.radians(21.0)) / math.sin(math.radians(12.0))
    asked: list[np.ndarray] = []

    def run(secs: float) -> None:
        for _ in range(round(secs / DT)):
            b.step()
            asked.append(b.law.a.copy())
            if (r := float(np.hypot(*b.p))) > 130.0:  # (the rail holds it)
                b.p, b.v = b.p * 130.0 / r, np.zeros(2)

    told = played(b, program(test, 0))
    b.run(START_S, lambda: bool(told))
    asked.append(b.law.a.copy())
    run(5.0)
    if cut == "a target":
        b.law.set_target((-60.0, 30.0))
    elif cut == "the end":
        b.bal.end()
    elif cut == "the ball lost":
        b.blind = True
        run(0.8)
        b.blind = False
    elif cut == "the ball on the far side":
        b.p, b.v = -b.law.goal(b.t), np.zeros(2)
    run(1.5)
    a = np.array(asked)
    rate = np.diff(a, axis=0) / DT
    change = np.diff(rate, axis=0) / DT
    assert np.hypot(*a.T).max() <= b.law.a_cap * (1 + 1e-9)
    assert np.hypot(*rate.T).max() <= b.law.w_cap * (1 + 1e-9)
    assert np.hypot(*change.T).max() <= b.law.dw * (1 + 1e-9)


def test_a_program_the_law_may_not_run_is_refused_with_the_numbers(rig_json):
    law, p = Bench(rig_json).law, program("F6", 0)
    check(program("G4", 0), law)
    check(p, law)
    fast = dataclasses.replace(p, path=reference.path("circle", 60.0, 1.0, 3.0, 24.0))
    with pytest.raises(ValueError, match=r"test F6: the path asks \d+ mm/s² of acceleration, more than the tilt cap"):
        check(fast, law)
    far = dataclasses.replace(p, path=reference.path("circle", 101.0, 9.0, 3.0, 24.0))
    with pytest.raises(ValueError, match=r"test F6: the path asks 101 mm from the centre, past the reach \(100\)"):
        check(far, law)
    with pytest.raises(ValueError, match="test G1: this Balance takes no target"):
        check(program("G1", 0), lambda t, est: np.zeros(6))
    aims = SimpleNamespace(r=np.zeros(2), set_target=print, check_path=print, set_path=print)
    check(program("G1", 0), aims)
    with pytest.raises(ValueError, match="test H1: this Balance takes no push"):
        check(program("H1", 0), aims)


def test_a_ball_that_never_comes_home_starts_nothing(rig_json):
    b = Bench(rig_json, xy=(70.0, 0.0))
    b.blind = True
    told = played(b, program("G1", 0))
    b.run(3.0)
    assert told == []


def pushed(b: Bench, test: str, secs: float) -> tuple[list[tuple], np.ndarray]:
    """What was told in the first `secs` s of the test's clock, and the ball's track (t, x, y, speed)."""
    p = program(test, 0)
    told = played(b, p)
    b.run(START_S, lambda: bool(told))
    b.run(secs)
    return told, np.array(b.track)


@pytest.mark.parametrize("late", [0.0, 0.04], ids=["prompt", "40 ms late"])
@pytest.mark.parametrize("test", ["H1", "H3", "H6"])
def test_a_push_sends_the_ball_through_the_centre_at_its_speed_and_the_law_brings_it_back(rig_json, test, late):
    b = Bench(rig_json, late=late, drag=113.0)
    told, track = pushed(b, test, PUSH_EVERY_S - 0.1)
    (_, t0), first, home, (_, at, vx, vy) = told
    assert first[1:] == program(test, 0).targets[0][1:] and home[1:] == CENTRE
    assert PUSH_AT_S - DT <= home[0] - t0 <= PUSH_AT_S + PUSH_WAIT_S and (vx, vy) == program(test, 0).pushes[0][1:]
    asked = math.hypot(vx, vy)
    way = track[:, 1:3] @ [vx / asked, vy / asked]
    k = int(np.argmax((track[:, 0] > at) & (way >= 0)))
    assert track[k, 3] == pytest.approx(asked, rel=0.15) and way[k] < LET_GO_MM + 3.0, track[k]
    r = np.hypot(track[k:, 1], track[k:, 2])
    assert r.max() < 90.0 and r[int(BACK_S / DT) :].max() <= BACK_MM, (r.max(), r[int(BACK_S / DT) :].max())


def test_a_ball_that_does_not_rest_where_a_push_starts_is_not_pushed(rig_json):
    b = Bench(rig_json, drag=113.0)
    told = played(b, program("H3", 0))
    b.run(START_S, lambda: bool(told))
    while b.t < told[0][1] + PUSH_AT_S + PUSH_WAIT_S + 0.1:
        b.step()
        b.v = np.array([60.0, 0.0])  # (something keeps it rolling)
    b.run(1.0)
    assert [x[0] for x in told if x[0] == "push"] == [] and len(told) == 2


@pytest.mark.parametrize(
    "off",
    [{"ok": False}, {"vel": np.array([0.0, 40.0])}, {"pos": np.array([-30.0, 0.0])}],
    ids=["not seen", "rolling", "elsewhere"],
)
def test_a_push_that_is_due_waits_for_the_ball_to_rest_where_it_starts(off):
    law: Any = SimpleNamespace(
        r=np.zeros(2), set_target=lambda xy: None, throw=lambda xy, v: pushes.append(v), thrown_at=None
    )
    pushes: list[tuple] = []
    program = Program("wait", 0, 10.0, ((0.0, -60.0, 0.0),), ((1.0, 100.0, 0.0),))
    play = Play(program, law, lambda t: None, lambda x, y: None, lambda t, v: pushes.append((t, v)))
    at_home = {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2)}
    there = {**at_home, "pos": np.array([-60.0, 0.0])}
    play.tick(0.0, at_home)
    play.tick(REST_S, at_home)
    for t in np.arange(0.1, 1.4, 0.1):
        play.tick(REST_S + t, {**there, **off} if t < 1.25 else there)
        assert pushes == ([(100.0, 0.0)] if t > 1.25 else [])
    law.thrown_at = 2.5
    for t in (3.0, 3.1):
        play.tick(REST_S + t, at_home)
    assert pushes == [(100.0, 0.0), (2.5, (100.0, 0.0))], "told once, with when the law let go"


@pytest.mark.parametrize("then", ["another target", "the ball lost"])
def test_a_push_called_off_before_the_law_begins_it_is_not_made(rig_json, then):
    b = Bench(rig_json, drag=113.0)
    b.run(1.0)
    b.law.throw(CENTRE, (200.0, 0.0))
    if then == "another target":
        b.law.set_target((40.0, 0.0))
    else:
        b.law(b.t, no_ball())
    b.step()
    assert b.law.way is None or not b.law.way.thrown
    b.run(2.0)
    assert max(speed for *_, speed in b.track) < 150.0


def test_a_target_told_after_a_push_is_gone_to_from_the_ball_not_from_the_push(rig_json):
    b = Bench(rig_json, drag=113.0)
    pushed(b, "H6", PUSH_EVERY_S - 0.1)
    assert float(np.hypot(*b.p)) < REST_MM and (b.law.way, b.law.walked) == (None, None)
    b.law.set_target((40.0, 0.0))
    b.step()
    assert b.law.way is not None
    (x, y), v, *_ = b.law.way.at(0.0)
    assert math.dist((x, y), b.p) < 3.0 and math.hypot(*v) < 30.0


def test_a_ball_lost_on_its_run_up_is_not_thrown_when_it_is_found_again(rig_json):
    b = Bench(rig_json, drag=113.0)
    told, _ = pushed(b, "H1", PUSH_AT_S + 0.4)
    assert b.law.way is not None and b.law.way.thrown
    b.blind = True
    b.run(0.7)
    assert b.law.way is None and b.law.thrown is None
    b.blind = False
    b.run(2.0)
    assert float(np.hypot(*b.p)) <= REST_MM and [x for x in told if x[0] == "push"] == []


def test_the_end_on_a_run_up_stops_the_ball(rig_json):
    b = Bench(rig_json, drag=113.0)
    pushed(b, "H6", PUSH_AT_S + 0.4)
    assert b.law.way is not None and b.law.way.thrown and b.end() <= END_S
    b.run(1.0)
    assert float(np.hypot(*b.p)) <= 2 * REST_MM and b.track[-1][3] == 0.0


@pytest.mark.parametrize("late", [0.0, 0.04], ids=["prompt", "40 ms late"])
@pytest.mark.parametrize("v", [(0.0, 0.0), (150.0, 0.0), (-120.0, 200.0)], ids=["at rest", "outward", "across"])
def test_an_ended_balance_leaves_the_ball_at_rest_near_the_middle(rig_json, v, late):
    b = Bench(rig_json, late=late, drag=113.0)
    b.law.set_target((60.0, 0.0))
    b.run(3.0)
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
    """For a ball that never comes to rest, to the law."""
    state = BallKF.state
    monkeypatch.setattr(BallKF, "state", lambda self: {**state(self), "lies": False, "holds": True})
    b = Bench(rig_json)
    b.run(1.0)
    assert END_S <= b.end() <= END_S + 1.5


def test_a_ball_that_nothing_holds_is_let_go_once_it_is_still(rig_json):
    """It never lies, and the plate under it never stands quite still."""
    b = Bench(rig_json, drag=2.0)
    b.law.set_target((60.0, 0.0))
    b.run(3.0)
    took = b.end()
    assert took < 3.0 and float(np.hypot(*b.p)) <= REST_MM and b.track[-1][3] < 30.0, (took, b.p, b.track[-1])


@pytest.mark.parametrize("x", [38.0, 40.0, 42.0])
def test_the_end_leaves_the_plate_level_not_at_the_tilt_that_held_this_ball(rig_json, x):
    """A ball lies where it is pulled 2 deg one way, and the next one put on the plate is not pulled so. On a plate that is left level it settles near by."""
    b = Bench(rig_json, xy=(x, 0.0), lean=(60.0, 0.0), drag=113.0, bumps=300.0)
    b.run(4.0)
    held = b.p.copy()
    left = ball_accel(b.host.setpoint, BALL.k) + b.lean
    b.end()
    b.run(3.0)
    level = ball_accel(b.host.setpoint, BALL.k) + b.lean
    assert np.hypot(*level) < 60.0 and b.track[-1][3] == 0.0 and np.hypot(*b.p) < REST_MM, (held, left, level, b.p)


@pytest.mark.parametrize("way", [0.0, 37.0, 160.0])
def test_a_base_that_leans_as_far_as_the_bench_does_is_left_level_enough_for_the_ball(rig_json, way):
    """REAL's base leans by up to 2.1 deg, and a tennis ball rolls on from 1.0 deg."""
    lean, way = 6327.0 * math.sin(math.radians(2.1)), math.radians(way)
    b = Bench(rig_json, xy=(60.0, 0.0), lean=(lean * math.cos(way), lean * math.sin(way)), drag=113.0)
    b.run(2.0)
    b.end()
    b.run(4.0)
    left = ball_accel(b.host.setpoint, BALL.k) + b.lean
    assert np.hypot(*left) < 113.0 and b.track[-1][3] == 0.0 and np.hypot(*b.p) <= REST_MM, (left, b.p)


def test_the_end_stops_the_orders_and_the_meter(rig_json):
    b = Bench(rig_json)
    told = played(b, program("G5", 0))
    b.run(2.0)
    b.bal.on_sight = lambda *_: pytest.fail("a frame after the end was scored")
    n = len(told)
    b.end()
    assert n >= 2 and len(told) == n


LEAN = np.array([120.0, -90.0])  # mm/s² a ball feels on the plate's base: 1.4 deg off level (REAL 12-24: 0.7 to 1.8)


@pytest.mark.parametrize("learns", [True, False], ids=["learnt", "the base alone rolls it off"])
def test_the_ball_stays_on_a_plate_whose_base_is_not_level(rig_json, learns):
    b = Bench(rig_json, lean=LEAN, drag=113.0)
    told = played(b, program("G2", 0))
    b.run(14.0)
    assert len(told) >= 4
    if learns:
        b.end()
    else:
        b.bal.levelling, b.bal.lean = True, np.zeros(2)
    b.run(6.0)
    r = float(np.hypot(*b.p))
    assert (r <= 2 * REST_MM and b.track[-1][3] == 0.0) if learns else r > 140.0, (r, b.track[-1])


def led_about(b: Bench, secs: float) -> None:
    """The ball brought to and fro: rolling, it shows the plate's level (at rest it shows what pulls it in one place)."""
    for x, y in ((40.0, 0.0), (0.0, 40.0), (-40.0, 0.0), (0.0, -40.0)) * math.ceil(secs / 4):
        b.law.set_target((x, y))
        b.run(1.0)


def test_a_plate_that_lost_its_ball_rests_at_the_level_the_ball_had_shown(rig_json):
    b = Bench(rig_json, lean=LEAN, drag=113.0)
    led_about(b, 12.0)
    b.p = np.array([400.0, 0.0])  # (taken away)
    b.blind = True
    b.run(3.0)
    assert np.hypot(*(b.law.a + LEAN)) < 60.0, b.law.a


def test_the_plate_goes_by_the_level_the_ball_shows_now(rig_json):
    """The base comes to lean the other way (the board is moved): 12 s on, that is the level."""
    b = Bench(rig_json, lean=LEAN, drag=113.0)
    led_about(b, 12.0)
    b.lean = -LEAN
    led_about(b, 12.0)
    assert b.bal.lean @ LEAN < -0.3 * LEAN @ LEAN, b.bal.lean


def test_a_balance_ends_once(rig_json, monkeypatch):
    b = Bench(rig_json, xy=(60.0, 0.0))
    b.run(0.5)
    told: list = []
    monkeypatch.setattr(b.law, "set_target", told.append)
    b.bal.end()
    b.bal.end()
    assert told == [CENTRE]


def test_a_plate_with_no_ball_leans_no_farther_than_the_law_may_whatever_level_it_is_told(rig_json):
    law = Bench(rig_json).law
    for k in range(600):
        law(k * DT, no_ball((-9000.0, 0.0)))
    assert float(np.hypot(*law.a)) == pytest.approx(law.a_cap, rel=1e-3)


@pytest.mark.parametrize("held_s", [1.0, 1.5, 3.0])
def test_a_ball_held_for_a_moment_does_not_teach_the_plate_a_level_it_has_not(rig_json, held_s):
    """A hand holds the ball 30 mm out: the law tilts the plate to its cap against it, and none of that tilt is a base that leans."""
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
    """The page leaves soon after the ball came: it is brought to rest first, on a base that is 2.4 deg off level."""
    b = Bench(rig_json, xy=(60.0, 0.0), lean=(237.0, 178.0), drag=113.0)
    b.run(seen_s)
    took = b.end()
    b.run(5.0)
    r, speed = float(np.hypot(*b.p)), b.track[-1][3]
    assert took <= END_S + 1.5 and r <= 2 * REST_MM and speed == 0.0, (took, r, speed, b.bal.lean)


@pytest.mark.parametrize(
    "deg, way, target, secs", [(2.3, 210, 60.0, 0.3), (2.34, 250, 60.0, 0.4), (2.2, 300, 80.0, 0.6)]
)
def test_a_short_balance_on_a_leaning_base_leaves_its_ball_at_rest(deg, way, target, secs):
    """On the simulated machine, a trial that is over while its ball is on the way to its first target."""
    level = (deg * math.cos(math.radians(way)), deg * math.sin(math.radians(way)))
    p = Program("short", 0, secs, ((0.0, target, 0.0),))
    _, log = scenarios.run(
        {"kind": "test", "program": p, "level": level}, "tennis", seed=1, truth=resolve("tennis:relief=0")
    )
    r, speed = float(np.hypot(*log["pos"][-1])), float(np.hypot(*log["vel"][-1]))
    assert r <= REST_MM and speed < 1.0, (r, speed, log["level"])
