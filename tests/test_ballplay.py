"""host/session/ballplay.py: a test's orders on the host's own clock. The ball rolls on the pose the Balance asks for (tests/ballbench.py)."""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from control import reference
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
from control.pointplan import LET_GO_MM
from host.session.ballplay import Play, check
from host.session.modes import END_S

from tests.ballbench import DT, Bench, played
from tests.estimates import no_ball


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
    # (a plate later than the host takes it for reads as a pull of the ball, and the run-up makes up for it)
    assert track[k, 3] == pytest.approx(asked, rel=0.25 if late else 0.05) and way[k] < LET_GO_MM + 3.0, track[k]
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
