"""control/ballgate.py: which sightings are the ball on the plate (size, reach, two that agree), and how big that ball is."""

from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from control.ballgate import (
    AIR_MM,
    GAP_S,
    HOLD_S,
    MOVED_PX,
    NUDGE_MM,
    NUDGE_S,
    STILL_S,
    SUNK_MM,
    V_MAX,
    BallGate,
    BallSize,
    Nudge,
)
from host.session.modes import Balance
from hw.ball import BALLS
from hw.camera import Camera, Frame
from tests.livestub import host_stub

DT = 0.008


def tracked() -> BallGate:
    g = BallGate()
    assert g.judge(0.0, (10.0, 0.0), 0.0) == "unconfirmed"  # one sighting starts nothing
    assert g.judge(DT, (11.0, 0.0), 0.0) == "new"
    return g


def test_a_new_track_takes_two_sightings_that_agree():
    g = BallGate()
    assert g.judge(0.0, (10.0, 0.0), 0.0) == "unconfirmed"
    assert g.judge(DT, (-60.0, 90.0), 0.0) == "unconfirmed"  # elsewhere: not the same thing
    assert g.judge(2 * DT, (-59.0, 90.0), 0.0) == "new"


def test_a_stray_while_tracking_is_refused_and_the_ball_goes_on():
    g = tracked()
    assert g.judge(2 * DT, (80.0, -40.0), 0.0) == "far"
    assert g.judge(3 * DT, (13.0, 0.0), 0.0) == "track"
    assert g.judge(4 * DT, (80.0, -40.0), 0.0) == "far"  # (two strays with the ball seen in between confirm nothing)


def test_a_push_inside_the_balls_speed_is_taken_at_once():
    g = tracked()
    assert g.judge(2 * DT, (11.0 + V_MAX * DT, 0.0), 0.0) == "track"


def test_a_ball_lost_to_something_else_is_taken_back_on_its_second_frame():
    g = tracked()
    assert g.judge(2 * DT, (-110.0, 0.0), 0.0) == "far"
    assert g.judge(3 * DT, (-111.0, 0.0), 0.0) == "new"


def test_after_a_gap_the_ball_takes_two_frames_and_is_the_same_one_if_it_could_have_got_there():
    g = tracked()
    t = DT + 4 * GAP_S
    assert g.judge(t, (44.0, -124.0), 0.0) == "unconfirmed"
    assert g.judge(t + DT, (12.0, 0.0), 0.0) == "unconfirmed"
    assert g.judge(t + 2 * DT, (13.0, 0.0), 0.0) == "track"


def test_the_height_says_air_or_no_ball():
    g = tracked()
    assert g.judge(2 * DT, (12.0, 0.0), AIR_MM + 1) == "air"
    assert g.judge(3 * DT, (12.0, 0.0), -SUNK_MM - 1) == "sunk"
    assert g.judge(4 * DT, (12.0, 0.0), None) == "track"  # no diameter to tell: judged by its place


def seen(size: BallSize, rest: float, seconds: float, speed: float, t0: float = 0.0) -> float:
    """`seconds` of sightings needing a resting radius `rest`, moving `speed` px/s; the radius read at the end."""
    return [size.radius(t0 + i * DT, (600.0 + speed * i * DT, 400.0), rest) for i in range(int(seconds / DT) + 1)][-1]


def test_another_ball_is_adopted_once_it_shows_alike_and_moves():
    size = BallSize(33.5)
    assert seen(size, 20.0, HOLD_S / 2, 200.0) == 33.5  # not long enough yet
    assert abs(seen(BallSize(33.5), 20.0, HOLD_S + 0.1, 200.0) - 20.0) < 0.1


def test_a_round_thing_that_never_moves_is_no_new_ball():
    assert seen(BallSize(33.5), 20.0, 3.0, 0.0) == 33.5
    assert seen(BallSize(33.5), 20.0, 3.0, 0.9 * MOVED_PX / 3.0) == 33.5  # (drift under the threshold)


def test_a_size_that_will_not_hold_still_is_no_ball():
    size = BallSize(33.5)
    got = [
        size.radius(i * DT, (600.0 + i, 400.0), 14.0 + 0.15 * i) for i in range(100)
    ]  # growing: something coming down
    assert got[-1] == 33.5


def test_the_configured_ball_is_read_as_itself_after_another():
    size = BallSize(33.5)
    seen(size, 20.0, 1.0, 200.0)
    assert size.radius(2.0, (600.0, 400.0), 33.0) == 33.5
    assert abs(size.radius(2.01, (600.0, 400.0), 21.0) - 20.0) < 0.1
    assert size.radius(2.02, (600.0, 400.0), None) == 33.5  # no diameter: the configured one


def test_the_resting_radius_read_from_a_sighting_is_the_balls_own_whatever_is_configured(rig_json):
    cam, tennis = Camera(rig_json), BALLS["tennis"]
    bal = Balance(lambda t, est: np.zeros(6), tennis.k, tennis.radius_mm, cam)
    c, s, x = np.cos(0.15), np.sin(0.15), cam.center + np.array([0.0, 0.0, 30.0])
    R = np.array([[1.0, 0, 0], [0, c, -s], [0, s, c]])
    for name in ("pingpong", "golf", "tennis"):
        r = BALLS[name].radius_mm
        p = x + R @ np.array([60.0, -35.0, cam.plate_top + r])
        f = Frame(0.0, 0.0, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r))
        rest = bal.resting_radius(f, R, x)
        assert rest is not None and abs(rest - r) < 0.5, name


def test_a_balance_set_for_tennis_follows_a_rolling_ping_pong_ball(rig_json):
    cam, tennis, r = Camera(rig_json), BALLS["tennis"], BALLS["pingpong"].radius_mm
    R, x = np.eye(3), cam.center + np.array([0.0, 0.0, 30.0])
    bal = Balance(lambda t, est: np.zeros(6), tennis.k, tennis.radius_mm, cam, base=np.array([0.0, 0, 30, 0, 0, 0]))
    host = SimpleNamespace(setpoint=np.array([0.0, 0, 30, 0, 0, 0]), ticks=deque(), belief=lambda t: (R, x, 0.0))
    bal.pose(0.0, host)
    for i in range(1, 101):
        p = x + np.array([20.0 + 0.8 * i, -10.0, cam.plate_top + r])  # 100 mm/s
        bal.frame(Frame(i * DT, i * DT, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r)), host)
    assert bal.est.x is not None and np.hypot(*(bal.est.x[:2] - [100.0, -10.0])) < 2.0
    radius = bal.est.state()["radius"]
    assert radius == pytest.approx(r, abs=0.5)
    stray = x + np.array([-100.0, 0.0, cam.plate_top + tennis.radius_mm])
    bal.frame(
        Frame(101 * DT, 101 * DT, cam.project(stray, R), np.zeros(2), d_px=cam.diameter(stray, R, tennis.radius_mm)),
        host,
    )
    assert bal.est.state()["radius"] == radius and bal.est.seen == 100 * DT
    bal.frame(Frame(102 * DT, 102 * DT, cam.project(p, R), np.zeros(2)), host)
    assert bal.est.state()["radius"] == radius and bal.est.seen == 102 * DT


def test_the_plate_goes_out_and_back_once_for_a_still_outline():
    nudge, thing = Nudge(), (600.0, 400.0, 20.0)
    assert nudge(0.0, None) == 0.0
    xs = [nudge(1.0 + i * DT, thing) for i in range(int(3 * NUDGE_S / DT))]
    assert max(xs) == pytest.approx(NUDGE_MM, rel=1e-3) and max(np.abs(np.diff(xs))) < 0.3  # no jump
    assert xs[-1] == 0.0 and all(x == 0.0 for x in xs[int(NUDGE_S / DT) + 1 :])  # the same outline is not tried again


@pytest.mark.parametrize("on_plate", [True, False], ids=["a ball at rest", "a thing of the room"])
def test_a_still_ping_pong_ball_under_a_tennis_balance_shows_itself_and_a_thing_of_the_room_does_not(
    rig_json, on_plate
):
    cam, tennis, r = Camera(rig_json), BALLS["tennis"], BALLS["pingpong"].radius_mm
    R, home = np.eye(3), np.array([0.0, 0, 30, 0, 0, 0])
    bal = Balance(lambda t, est: np.zeros(6), tennis.k, tennis.radius_mm, cam, base=home)
    host = SimpleNamespace(setpoint=home.copy(), ticks=deque())
    host.belief = lambda t: (R, cam.center + host.setpoint[:3], 0.0)
    there = cam.center + home[:3] + np.array([40.0, -10.0, cam.plate_top + r])
    moved = 0.0
    for i in range(int((STILL_S + 2 * NUDGE_S) / DT)):
        host.setpoint = bal.pose(i * DT, host)
        moved = max(moved, host.setpoint[0])
        p = there + host.setpoint[:3] - home[:3] if on_plate else there
        bal.frame(Frame(i * DT, i * DT, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r)), host)
    assert moved == pytest.approx(NUDGE_MM, rel=1e-3)
    if on_plate:
        assert bal.est.x is not None and np.hypot(*(bal.est.x[:2] - [40.0, -10.0])) < 2.0
    else:
        assert bal.est.x is None


def test_a_ball_an_earlier_trial_saw_is_tracked_from_its_second_frame_and_the_configured_one_still_is(rig_json):
    """The size learned in one trial (BallSize.other) is recalled by the next one's Balance: no STILL_S, nudge and HOLD_S over again."""
    cam, tennis = Camera(rig_json), BALLS["tennis"]
    R, x = np.eye(3), cam.center + np.array([0.0, 0.0, 30.0])
    host = SimpleNamespace(setpoint=np.array([0.0, 0, 30, 0, 0, 0]), ticks=deque(), belief=lambda t: (R, x, 0.0))
    for name, seen_mm in (("pingpong", BALLS["pingpong"].radius_mm), ("tennis", BALLS["pingpong"].radius_mm)):
        r = BALLS[name].radius_mm
        bal = Balance(lambda t, est: np.zeros(6), tennis.k, tennis.radius_mm, cam, base=host.setpoint.copy())
        bal.size.recall(seen_mm)
        bal.pose(0.0, host)
        p = x + np.array([40.0, -10.0, cam.plate_top + r])  # still: unknown, it would wait for the nudge
        for i in (1, 2):
            bal.frame(Frame(i * DT, i * DT, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r)), host)
        assert bal.est.x is not None and np.hypot(*(bal.est.x[:2] - [40.0, -10.0])) < 1.0, name
        assert bal.read_mm == pytest.approx(r, abs=0.5), name


def test_a_ball_the_gate_calls_new_starts_the_filter_at_its_place(rig_json):
    """Corrected toward it from the last one's track, the filter would be between the two balls, at a speed neither has."""
    cam, golf = Camera(rig_json), BALLS["golf"]
    R, x = np.eye(3), cam.center + np.array([0.0, 0.0, 30.0])
    level = np.array([0.0, 0, 30, 0, 0, 0])
    bal = Balance(lambda t, est: np.zeros(6), golf.k, golf.radius_mm, cam, base=level, log=False)
    host = host_stub(setpoint=level, belief=lambda t: (R, x, 0.0))
    said = ["track"] * 20 + ["new"]
    bal.gate = SimpleNamespace(judge=lambda t, xy, height: said.pop(0))  # pyright: ignore[reportAttributeAccessIssue] — the gate's word is given
    for i in range(1, 22):
        at = np.array([60.0, 0.0]) if i < 21 else np.array([-60.0, 40.0])
        p = x + np.array([*at, cam.plate_top + golf.radius_mm])
        bal.frame(Frame(i * DT, i * DT, cam.project(p, R), at, d_px=cam.diameter(p, R, golf.radius_mm)), host)
    got = bal.est.state()
    assert not said and np.hypot(*(got["pos"] - at)) < 0.5 and np.hypot(*got["vel"]) < 1.0, got
