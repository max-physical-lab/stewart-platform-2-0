"""The end of a Balance (host/session/modes.py `end`): the ball put down at rest on a level plate whatever it was doing (#1923), and the plate's level, which is
what the ball showed of it (tests/ballbench.py). And the watchdog's end of one (host/served/realwatch.py `watch`) when the platform's pose is lost: no tick asks a
mode for a pose then, so no ball can be put down. Through the real hub: tests/test_balance_ending_emu.py."""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from control.balltests import CENTRE, REST_MM, Program, program
from control.estimator import BallKF, ball_accel
from evals import scenarios
from hw.ballsample import resolve
from host.safety.trialmeter import Trial
from host.served import realwatch
from host.session.modes import END_S, Balance

from tests.ballbench import BALL, DT, Bench, played
from tests.estimates import no_ball
from tests.livestub import host_stub, live_stub, session_stub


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
    """For a ball that never lies still by the centre: the plate rests at END_S anyway, and says the ball is rolling."""
    state = BallKF.state
    monkeypatch.setattr(BallKF, "state", lambda self: {**state(self), "vel": np.array([50.0, 0.0])})
    b = Bench(rig_json)
    b.run(1.0)
    assert END_S <= b.end() <= END_S + 1.5
    assert b.bal.rolling


def test_a_tilt_the_ball_was_never_seen_to_lie_on_is_not_called_at_rest(rig_json):
    """The filter's level did not hold the ball and the time is up before another tilt was tried: slow under feedback says nothing of the tilt it gets."""
    b = Bench(rig_json, drag=113.0)
    b.run(3.0)
    b.bal.end()
    b.bal.tried, b.bal.end_by, b.bal.still = True, b.t, b.t
    b.run(0.2)
    assert b.bal.levelling and b.bal.rolling and b.track[-1][3] < 3.0


@pytest.mark.parametrize("drag", [0.0, 2.0], ids=["no drag", "faint drag"])
def test_a_smooth_ball_on_a_leaning_base_is_left_at_rest(rig_json, drag):
    """A ball nothing holds (golf, ping-pong: drag ~0, breakaway ~4 mm/s²) on a base leaning 2.1 deg: the
    plate first rests at the filter's level, which stops ~70 mm/s² short of the true one with the ball
    resting in one place, and the ball rolled off it (576 mm out in 4 s, red on the old end). It is taken
    back and rested at the tilt that held it still where it lay, which here is the true level."""
    lean = 6327.0 * math.sin(math.radians(2.1))
    b = Bench(rig_json, xy=(60.0, 0.0), lean=(lean, 0.0), drag=drag)
    b.run(3.0)
    b.end()
    b.run(4.0)
    left = ball_accel(b.host.setpoint, BALL.k) + b.lean
    assert np.hypot(*left) < 60.0 and b.track[-1][3] < 3.0 and np.hypot(*b.p) <= REST_MM and not b.bal.rolling, (
        left,
        b.p,
        b.track[-1],
    )


def test_a_ball_that_nothing_holds_is_let_go_once_it_is_still(rig_json):
    """It never lies, and the plate under it never stands quite still."""
    b = Bench(rig_json, drag=2.0)
    b.law.set_target((60.0, 0.0))
    b.run(3.0)
    took = b.end()
    assert took < 3.0 and float(np.hypot(*b.p)) <= REST_MM and b.track[-1][3] < 30.0, (took, b.p, b.track[-1])


def test_the_end_leaves_the_plate_level_not_at_the_tilt_that_held_this_ball(rig_json):
    """A ball lies where it is pulled 2 deg one way, and the next one put on the plate is not pulled so. On a plate that is left level it settles near by:
    one off by well under what holds the ball (its drag, 113 mm/s²). The median of three: one start in 60 ends 90 to 150 off, whatever the ball is taken for."""
    off = []
    for x in (38.0, 40.0, 42.0):
        b = Bench(rig_json, xy=(x, 0.0), lean=(60.0, 0.0), drag=113.0, bumps=300.0)
        b.run(4.0)
        b.end()
        b.run(3.0)
        off.append(float(np.hypot(*(ball_accel(b.host.setpoint, BALL.k) + b.lean))))
        assert b.track[-1][3] == 0.0 and np.hypot(*b.p) < REST_MM, (x, b.p)
    assert np.median(off) < 60.0, off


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


def _to_end(bal: Balance, ends: str, lost: str | None):
    """A hub whose Balance is to end, because its page has left, its time is up or both -> (it, its log's events, the holds it was asked for)."""
    told: list[str] = []
    held: list[str | None] = []
    log = SimpleNamespace(add=lambda what, **_: told.append(what))
    session = session_stub(host=host_stub(mode=bal, power="on", lost=lost, t=20.0), log=log)

    def hold(why=None, ends=None):
        assert ends is bal, "the hold does not say what it ends: it would end what took the Balance's place"
        held.append(why)

    live = live_stub(session=session, hold=hold)
    if ends != "its time is up":
        live.started_by = 1
    if ends != "its page has left":
        live.trials.trial = Trial("balance", 1.0, 0.0, 10.0)
    return live, told, held


@pytest.mark.parametrize("ends", ["its page has left", "its time is up"])
def test_with_the_pose_lost_no_ball_is_put_down(rig_json, ends):
    """No tick asks a mode for a pose then: the hold comes at once, and the tape does not say that the ball was brought to the centre from here on."""
    b = Bench(rig_json)
    live, told, held = _to_end(b.bal, ends, "no platform pose")
    realwatch.watch(live)
    assert len(held) == 1 and not b.bal.ending and told == []


@pytest.mark.parametrize("ends", ["its page has left", "its time is up", "both at once"])
def test_a_pose_lost_while_the_ball_is_put_down_ends_the_wait_and_a_trial_whose_time_was_up_is_done(rig_json, ends):
    """No tick would ever level the plate. A hold with a reason ends the trial for it: a page that left as the time ran out is none."""
    b = Bench(rig_json)
    live, told, held = _to_end(b.bal, ends, None)
    realwatch.watch(live)
    assert held == [] and b.bal.ending and told == ["put_down"]
    live.session.host.lost = "no platform pose"
    realwatch.watch(live)
    (why,) = held
    assert (why is not None and "no longer leads" in why) if ends == "its page has left" else why is None
