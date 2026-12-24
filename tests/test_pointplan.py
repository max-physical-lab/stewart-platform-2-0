"""control/pointplan.py: the way to a new rest point stays within the acceleration, jerk and speed it was given, starts where the ball is, ends at
rest on the target and never leaves the segment between them, whatever the ball and the plate do as it starts. A target told while a way is walked
goes on from that way instead, and never sends the point off the plate. control/balancer.py follows it: the score's goal stays the target, and the
command stays within its bounds whatever the estimate does with a way being planned."""

import math

import numpy as np
import pytest
from ruckig import Ruckig, RuckigError

from control.balancer import ON_WAY_MM, Balancer, ControlSpec
from control.pointplan import (
    EASY,
    HELD_JERK,
    HELD_MM,
    HELD_S,
    LET_GO_MM,
    OUT_MM,
    THROW_JERK,
    RunUp,
    onward,
    plan,
    throw,
)
from control.reference import path
from host.base.tracking import RAIL_MM
from tests.test_balancer import K_BALL, PIVOT, RATE, adversarial

A_MAX, J_MAX, V_MAX = 800.0, 9000.0, 1000.0


def _walk(way, dt: float = 1e-3):
    ts = np.arange(0.0, way.duration + dt, dt)
    p, v, a = (np.array(x) for x in zip(*(way.at(t) for t in ts), strict=True))
    return ts, p, v, a


@pytest.mark.parametrize(
    ("pos", "vel", "target"),
    [
        ((0, 0), (0, 0), (60, 0)),
        ((-40, 25), (0, 0), (35, -50)),
        ((10, -5), (-120, 80), (-50, 40)),
    ],
    ids=["from rest, on an axis", "from rest, diagonal", "moving, partly toward the target"],
)
def test_the_way_keeps_its_bounds_and_ends_at_rest_on_the_target(pos, vel, target) -> None:
    way = plan(pos, vel, target, A_MAX, J_MAX, V_MAX)
    assert way is not None
    ts, p, v, a = _walk(way)
    u = np.subtract(target, pos) / math.dist(target, pos)
    assert np.allclose(p[0], pos) and np.allclose(v[0], (u @ vel) * u) and np.allclose(a[0], 0)
    assert (
        np.allclose(p[-1], target, atol=1e-6) and np.allclose(v[-1], 0, atol=1e-6) and np.allclose(a[-1], 0, atol=1e-6)
    )
    assert np.linalg.norm(a, axis=1).max() <= A_MAX * (1 + 1e-6)
    assert np.linalg.norm(a, axis=1).max() > 0.8 * A_MAX  # (it does use the bound: a test that can fail)
    assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 1e-3 <= J_MAX * (1 + 1e-3)


def test_a_throw_that_is_no_velocity_is_refused_and_changes_nothing() -> None:
    law = _bench_law()
    law.set_target((30.0, 0.0))
    for bad in ((0.0, 0.0), (float("nan"), 1.0), (1.0,)):
        with pytest.raises(ValueError, match="throw"):
            law.throw((0.0, 0.0), bad)
    assert law.thrown is None and tuple(law.r) == (30.0, 0.0)


@pytest.mark.parametrize("speed", [50.0, 300.0])
def test_a_throw_comes_to_its_speed_within_its_bounds_and_the_ball_is_let_go_of_past_the_point(speed) -> None:
    u, start = np.array([0.6, 0.8]), np.array([-46.0, -78.0])  # (90 mm before the point, 10 mm off the line)
    way = throw(start, (0.0, 0.0), speed * u, 2000.0)
    assert way is not None and way.thrown
    p, rows, t = start.copy(), [], 0.0
    while not way.lead(p, way.at(t)[1], t):  # (a ball that does as it is led)
        assert t < way.duration
        rows.append((p, *way.at(t)))
        p, t = p + way.at(t)[1] * 1e-3, t + 1e-3
    ball, r, v, a = (np.array(x) for x in zip(*rows, strict=True))
    assert np.allclose(r, ball) and np.allclose(v[0], 0) and np.allclose(a[0], 0) and np.allclose(v[-1], speed * u)
    assert 0 <= p @ u <= speed * 1e-3 + 1e-9, "as it goes past the point"
    assert np.linalg.norm(v, axis=1).max() <= speed + 1e-6
    assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 1e-3 <= THROW_JERK * (1 + 1e-3)
    assert np.allclose(np.diff(v, axis=0) / 1e-3, a[:-1], atol=THROW_JERK * 1e-3), (
        "the plate is told the speed's own rise"
    )
    point = plan((0, 0), (0, 0), (60, 0), A_MAX, J_MAX, V_MAX)
    assert point is not None and not point.thrown


def _run_up(speed: float = 100.0) -> RunUp:
    """From 60 mm before the point, along x."""
    way = throw((-60.0, 0.0), (0.0, 0.0), (speed, 0.0), 2000.0)
    assert way is not None
    return way


@pytest.mark.parametrize(
    ("seen", "goes"),
    [
        ([(-1.0, 100.0)], False),
        ([(0.0, 100.0)], True),
        ([(1.0, 108.0)], True),
        ([(1.0, 90.0)], False),
        ([(1.0, 250.0)], True),
        ([(1.0, 90.0), (2.0, 97.5)], True),
        ([(-2.0, 120.0), (-1.0, 90.0), (1.0, 90.0)], False),
        ([(LET_GO_MM - 0.1, 60.0)], False),
        ([(LET_GO_MM, 60.0)], True),
    ],
    ids=[
        "before the point",
        "at the point and the speed",
        "a little fast",
        "too slow",
        "much too fast",
        "got to the speed past the point",
        "through the speed before the point",
        "too slow, not far past",
        "too slow, far past",
    ],
)
def test_a_thrown_ball_is_let_go_of_past_the_point_at_the_speed_asked(seen, goes) -> None:
    way = _run_up()
    *before, last = [way.lead((x, 3.0), (v, 80.0), 0.5 + 0.01 * n) for n, (x, v) in enumerate(seen)]
    assert not any(before) and last is goes, "(80 mm/s across the way are no speed along it)"


@pytest.mark.parametrize(
    ("ball", "asked"), [(0.6, 1.0), (1.2, 1.2), (2.0, EASY)], ids=["slow", "a little fast", "much too fast"]
)
def test_a_ball_a_little_fast_on_its_run_up_goes_on_so_and_the_way_stays_on_its_line(ball, asked) -> None:
    way = _run_up()
    way.lead((-20.0, 9.0), (100.0 * ball, 30.0), 0.5)
    r, v, a = way.at(0.5)
    assert np.allclose(r, (-20.0, 0.0)) and np.allclose(v, (100.0 * asked, 0.0)) and np.allclose(a, 0.0)


def test_a_way_told_during_a_run_up_goes_on_from_the_ball_not_from_the_speed_it_should_have() -> None:
    way = _run_up(300.0)
    way.lead((-59.5, 4.0), (12.0, -5.0), HELD_S + 0.5)  # (held since the start: 300 mm/s asked by now)
    assert way.at(HELD_S + 0.5)[1][0] == pytest.approx(300.0)
    on = onward(way, HELD_S + 0.5, (0.0, 0.0), A_MAX, J_MAX, V_MAX)
    assert on is not None
    r, v, a = on.at(0.0)
    assert np.allclose(r, (-59.5, 4.0)) and np.allclose(v, (12.0, -5.0)) and np.allclose(a, (HELD_JERK * 0.5, 0.0))


def test_a_throw_on_a_plate_that_leans_little_takes_longer_and_leans_no_more() -> None:
    way = throw((-60.0, 0.0), (0.0, 0.0), (100.0, 0.0), 150.0)
    assert way is not None
    v, a = (np.array([way.at(t)[k][0] for t in np.arange(0.0, 1.0, 1e-3)]) for k in (1, 2))
    assert a.max() == pytest.approx(150.0) and v[-1] == pytest.approx(100.0) and np.argmax(v > 99.0) > 600


def test_the_plate_leans_ever_more_to_a_ball_that_is_held_on_its_run_up_until_it_goes() -> None:
    way, free = _run_up(), _run_up()

    def lean(x: float, t: float) -> float:
        way.lead((x, 0.0), (0.0, 0.0), t)
        assert way.at(t)[0][0] == pytest.approx(x), "the way waits for the ball"
        return float(way.at(t + 0.1)[2][0] - free.at(t + 0.1)[2][0])

    assert lean(-60.0, 0.0) == lean(-60.0, HELD_S) == 0.0
    assert lean(-60.0, HELD_S + 0.5) == pytest.approx(HELD_JERK * 0.5)
    assert lean(-60.0 + 0.9 * HELD_MM, HELD_S + 1.0) == pytest.approx(HELD_JERK), "a ball that gives a little is held"
    assert lean(-60.0 + HELD_MM, HELD_S + 1.01) == 0.0
    assert lean(-60.0, 2 * HELD_S + 1.51) == pytest.approx(HELD_JERK * 0.5), "held again, farther on"


def test_a_ball_that_does_not_get_to_the_point_is_not_thrown() -> None:
    law, est = _bench_law(), {"ok": True, "pos": np.array([-60.0, 0.0]), "vel": np.zeros(2), "bias": np.zeros(2)}
    law.throw((0.0, 0.0), (100.0, 0.0))
    ends = 2 * (60.0 / 100.0 + 2 * math.sqrt(100.0 / THROW_JERK))
    for t in np.arange(0.0, ends + 0.01, 0.005):
        law(t, est)
        assert (law.way is not None) == (t <= ends) and law.thrown_at is None
    assert law.walked is None and tuple(law.r) == (0.0, 0.0)


def test_the_point_of_a_throw_told_again_on_the_way_is_one_to_stop_at() -> None:
    law, est = _bench_law(), {"ok": True, "pos": np.array([-90.0, 0.0]), "vel": np.zeros(2), "bias": np.zeros(2)}
    law.throw((0.0, 0.0), (200.0, 0.0))
    law(0.0, est)
    assert law.way is not None and law.way.thrown
    law(0.25, {**est, "pos": np.array([-75.0, 0.0]), "vel": law.way.at(0.25)[1]})
    law.set_target((0.0, 0.0))
    law(0.26, {**est, "pos": np.array([-74.0, 0.0]), "vel": law.way.at(0.26)[1]})
    assert law.way is not None and not law.way.thrown and np.allclose(law.way.at(9.0)[0], 0, atol=1e-6)


def _bench_law() -> Balancer:
    law = Balancer(0.55, PIVOT, 19.511, ControlSpec())
    law.shape(18.47, 5078.0)
    return law


def _planned(pos, vel, a, bias, target):
    """The way the bench's law plans when it is told `target` with the ball at `pos` and `vel` and the plate giving `a` (mm, mm/s, mm/s²)."""
    law = _bench_law()
    law.set_target(target)
    law.a = np.asarray(a, float)
    law(
        0.0, {"ok": True, "pos": np.asarray(pos, float), "vel": np.asarray(vel, float), "bias": np.asarray(bias, float)}
    )
    assert law.way is not None
    return law.way


def _on_its_segment(way, pos, target) -> None:
    p = np.array([way.at(t)[0] for t in np.linspace(0, way.duration, 300)])
    n = math.dist(pos, target)
    u = np.subtract(target, pos) / n
    along, off = (p - pos) @ u, (p - pos) @ (-u[1], u[0])
    assert np.abs(off).max() < 1e-6 and along.min() > -1e-6 and along.max() < n + 1e-6, (pos, target)
    assert np.hypot(*p.T).max() < max(math.hypot(*pos), math.hypot(*target)) + 1e-6  # (so: on the plate)
    assert way.duration <= _planned(pos, (0, 0), (0, 0), (0, 0), target).duration + 1e-6


@pytest.mark.parametrize(
    ("pos", "vel", "a", "bias", "target"),
    [
        ((-73.4, -3.5), (-4.1, 8.5), (655, -416), (-127, 118), (0, 0)),
        ((2.9, 3.8), (-21.3, -17.1), (-152, 60), (-59, -92), (7, -79.7)),
        ((-112.8, -11.3), (-187.2, -19.2), (-865, 232), (-125, 233), (0, 0)),
        ((-11.9, 67.9), (364.7, -138.3), (312, 2079), (72, -46), (0, 0)),
        ((60, 0), (0, 0), (-1000, 0), (0, 0), (0, 0)),
    ],
    ids=["n at 27.89 s", "r at 15.23 s", "r at 16.44 s", "r at 22.15 s", "at rest, the plate 9° toward the target"],
)
def test_where_a_way_once_left_the_plate_it_stays_on_its_segment(pos, vel, a, bias, target) -> None:
    """The states of the REAL trials n and r (12-24) as the target changed: the ways planned there went 0.9 to 2.7 m out; and a start along the line
    whose way went 129 mm past the target (#1911)."""
    _on_its_segment(_planned(pos, vel, a, bias, target), pos, target)


def test_whatever_the_ball_and_the_plate_do_the_way_never_leaves_its_segment() -> None:
    """Every state a target can meet: the ball anywhere on the plate at any speed to plan_v and past it, the plate at any tilt to its cap, the
    filter's bias as large, the target anywhere in reach."""
    cap = Balancer(0.55, PIVOT, 19.511).a_cap
    rng = np.random.default_rng(0)

    def disk(most: float) -> np.ndarray:
        angle, r = rng.uniform(0, 2 * math.pi), most * rng.choice([0.0, 1.0, rng.uniform()])
        return r * np.array([math.cos(angle), math.sin(angle)])

    for _ in range(1500):
        pos, target = disk(140.0), disk(105.0)
        if math.dist(pos, target) > 1e-6:
            _on_its_segment(_planned(pos, disk(1.2 * ControlSpec.plan_v), disk(cap), disk(cap), target), pos, target)


def _tell(law: Balancer, t: float, target, pos, vel=(0.0, 0.0)):
    """`law` told `target`, then its tick at `t` with the ball at `pos` and `vel`: the way it walks from there."""
    law.set_target(target)
    law(t, {"ok": True, "pos": np.asarray(pos, float), "vel": np.asarray(vel, float), "bias": np.zeros(2)})
    assert law.way is not None
    return law.way


def _halfway(target=(80.0, 0.0), t: float = 0.35):
    """The law on its way from the centre to `target`, `t` s in, and that way."""
    law = _bench_law()
    way = _tell(law, 0.0, target, (0.0, 0.0))
    assert 0 < t < way.duration
    return law, way


@pytest.mark.parametrize("target", [(-40, 60), (80, 5), (0, 0)], ids=["across", "beside the one before", "back"])
def test_a_target_told_on_the_way_goes_on_from_the_ways_own_state(target) -> None:
    law, way = _halfway()
    here = way.at(0.35)
    assert min(float(np.linalg.norm(x)) for x in here[1:]) > 100  # (rolling and leaning: something to go on from)
    on = _tell(law, 0.35, target, here[0] + (6, -8), here[1] + (40, 40))
    assert np.allclose(np.concatenate(on.at(0.0)), np.concatenate(here), atol=1e-6)
    _, p, v, a = _walk(on)
    a_max, j_max = law.spec.plan * law.a_cap, law.spec.plan_jerk * law.w_cap
    assert np.linalg.norm(a, axis=1).max() <= a_max * (1 + 1e-6)
    assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 1e-3 <= j_max * (1 + 1e-3)
    assert np.allclose(p[-1], target, atol=1e-6) and np.allclose([v[-1], a[-1]], 0, atol=1e-6)


def test_a_target_nudged_on_the_way_does_not_send_it_past() -> None:
    """The way before may have been along one axis with all of the bounds: within half of each, the next could not stop where that one could."""
    for t in np.linspace(0.05, 0.85, 17):
        law, way = _halfway((84.0, 0.0), t)
        _, p, _, _ = _walk(_tell(law, t, (84.5, 0.0), way.at(t)[0]))
        assert p[:, 0].max() < 84.6, (t, p[:, 0].max())


@pytest.mark.parametrize("target", [(0.0, 60.0), (0.0, -105.0), (105.0, -40.0)])
def test_a_target_across_the_motion_is_gone_on_to_as_well(target) -> None:
    """The split toward the target alone leaves the axis the point rolls along too little to stop with: no such way stays on the plate."""
    law, way = _halfway((105.0, 0.0), 0.4)
    here = way.at(0.4)
    assert np.allclose(np.concatenate(_tell(law, 0.4, target, here[0]).at(0.0)), np.concatenate(here), atol=1e-6)


def test_targets_told_on_the_way_never_send_it_out_past_the_limit() -> None:
    """Targets on the rim of the reach, each told at any time on the way to the one before, the ball a little off the way. One that would go too far
    out is not walked: that way starts at the ball, on its segment."""
    rng = np.random.default_rng(1)
    law, t = _bench_law(), 0.0
    way, went_on, anew = _tell(law, t, (105.0, 0.0), (0.0, 0.0)), 0, 0
    for _ in range(3000):
        tau, angle = min(rng.uniform(0.02, 1.3), way.duration), rng.uniform(0, 2 * math.pi)
        t, target = law.way_t0 + tau, 105.0 * np.array([math.cos(angle), math.sin(angle)])
        here = way.at(t - law.way_t0)[0]
        ball = here + rng.uniform(-3, 3, 2)
        way = _tell(law, t, target, ball)
        start = way.at(0.0)[0]
        if np.allclose(start, ball):
            anew += 1
            _on_its_segment(way, ball, target)
        else:
            went_on += 1
            assert np.allclose(start, here)
            out = max(math.hypot(*way.at(x)[0]) for x in np.linspace(0, way.duration, 200))
            assert out <= max(OUT_MM, math.hypot(*here)) + 0.1, (here, target)
    assert went_on > 2000 and anew > 0  # (both were met)


def test_at_every_angle_a_way_onward_has_the_whole_bounds_and_no_more() -> None:
    """From rest it is as quick as the straight way with all of the bounds (a way with an even split of them takes 1.12 times as long along an axis),
    and the vector stays within them (with all of them on each axis it is √2 past them at 45°)."""
    at_rest = plan((0, 0), (0, 0), (1, 0), A_MAX, J_MAX, V_MAX)
    assert at_rest is not None
    for deg in range(0, 360, 5):
        target = 90.0 * np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg))])
        way, straight = (
            onward(at_rest, 0.0, target, A_MAX, J_MAX, V_MAX),
            plan((0, 0), (0, 0), target, A_MAX, J_MAX, V_MAX),
        )
        assert way is not None and straight is not None
        assert way.duration <= 1.002 * straight.duration, deg
        _, _, _, a = _walk(way)
        assert np.linalg.norm(a, axis=1).max() <= A_MAX * (1 + 1e-6), deg
        assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 1e-3 <= J_MAX * (1 + 1e-3), deg


@pytest.mark.parametrize("deg", [45, 60, 75])
def test_a_way_onward_that_turns_is_the_quickest_split_of_the_bounds(deg: int) -> None:
    """The target's own direction is the wrong split for a point that rolls on: there is no way with it here, or one 1.5 times as long. From rest at
    the same place the way is the shorter by the turn alone."""
    law, way = _halfway(t=0.6)
    here, target = way.at(0.6), 80.0 * np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg))])
    on = _tell(law, 0.6, target, here[0])
    assert np.allclose(np.concatenate(on.at(0.0)), np.concatenate(here), atol=1e-6)
    a_max, j_max = law.spec.plan * law.a_cap, law.spec.plan_jerk * law.w_cap
    from_rest = plan(here[0], (0, 0), target, a_max, j_max, law.spec.plan_v)
    assert from_rest is not None
    assert on.duration < 1.3 * from_rest.duration


@pytest.mark.parametrize("late", [0.005, 0.040])
@pytest.mark.parametrize("target", [(105.0, 0.0), (74.2, 74.2)], ids=["along an axis", "at 45°"])
@pytest.mark.parametrize("every", [0.5, 0.6])
def test_told_to_and_fro_across_the_reach_the_ball_stays_off_the_rail(target, every: float, late: float) -> None:
    """A point ball the law sees exactly, on a plate that follows the command `late` s behind (REAL's daemon: 35–40 ms). An even split of the bounds
    loses it along an axis, all of them on each axis at 45° with the plate late, and a way begun anew from the ball everywhere."""
    law, h = _bench_law(), 1 / 400
    p, v, out = np.zeros(2), np.zeros(2), 0.0
    streamed = [np.zeros(2)] * (round(late / h) + 1)
    for k in range(round((8 * every + 0.5) / h)):
        told, tick = divmod(k, round(every / h))
        if tick == 0 and told < 8:
            law.set_target(np.multiply(target, (-1) ** told))
        law(k * h, {"ok": True, "pos": p.copy(), "vel": v.copy(), "bias": np.zeros(2)})
        streamed.append(law.a.copy())
        v = v + h * streamed.pop(0)
        p = p + h * v
        out = max(out, math.hypot(*p))
    assert out < RAIL_MM - 5, out


@pytest.mark.parametrize(("off", "goes_on"), [(ON_WAY_MM - 0.5, True), (ON_WAY_MM + 0.5, False)])
def test_a_ball_off_the_way_is_planned_for_from_where_it_is(off: float, goes_on: bool) -> None:
    for target in ((-40.0, 60.0), (80.0, 0.0)):  # (another target, and the same one again)
        law, way = _halfway()
        here = way.at(0.35)[0]
        ball = here + (0.0, off)
        on = _tell(law, 0.35, target, ball)
        assert np.allclose(on.at(0.35 - law.way_t0)[0], here if goes_on else ball), target


def test_the_same_target_told_again_changes_nothing() -> None:
    law, way = _halfway()
    for t in (0.35, 0.40, 0.45):
        assert _tell(law, t, (80.0, 0.0), way.at(t)[0] + (5, 5), (30, 0)) is way and law.way_t0 == 0.0
    on = _tell(law, 0.50, (-40.0, 60.0), way.at(0.50)[0])
    for tau in (0.05, 0.10):  # (nor on a way that went on)
        assert _tell(law, 0.50 + tau, (-40.0, 60.0), on.at(tau)[0]) is on and law.way_t0 == 0.50


def test_a_way_onward_keeps_the_laws_three_limits() -> None:
    """Shares small enough that each limit binds within the reach."""
    law = Balancer(0.55, PIVOT, 19.511, ControlSpec(plan=0.1, plan_jerk=0.4, plan_v=60.0))
    law.shape(18.47, 5078.0)
    way = _tell(law, 0.0, (60.0, 0.0), (0.0, 0.0))
    here = way.at(0.8)
    on = _tell(law, 0.8, (-60.0, 60.0), here[0])
    assert np.allclose(on.at(0.0), here)
    _, _, v, a = _walk(on)
    for most, x in ((60.0, v), (0.1 * law.a_cap, a), (0.4 * law.w_cap, np.diff(a, axis=0) / 1e-3)):
        assert 0.8 * most < np.linalg.norm(x, axis=1).max() <= most * (1 + 1e-3)


@pytest.mark.parametrize(
    ("start", "target"), [((130.0, 0.0), (0.0, 60.0)), ((0.0, 0.0), (120.0, 0.0))], ids=["it started", "it is told"]
)
def test_a_way_goes_on_as_far_out_as_its_own_start_or_target_is(start, target) -> None:
    """Past OUT_MM, from the ball's own place at the rail or to a target there, there is nothing nearer to keep to."""
    law = _bench_law()
    way = _tell(law, 0.0, (0.0, 0.0) if start[0] else (60.0, 0.0), start)
    here = way.at(0.2)[0]
    assert np.allclose(_tell(law, 0.2, target, here + (0, 3)).at(0.0)[0], here)


def test_a_ball_lost_on_the_way_is_planned_for_from_where_it_is_found() -> None:
    law, way = _halfway()
    law(0.35, {"ok": False})
    ball = way.at(0.36)[0] + (5, 5)  # (near where the way would have it)
    for target in ((80.0, 0.0), (-40.0, 60.0)):
        anew = _tell(law, 0.36, target, ball)
        assert np.allclose(anew.at(0.0)[0], ball) and np.allclose(anew.at(0.0)[2], 0)
        law(0.36, {"ok": False})


def _walked(target=(80.0, 0.0)) -> tuple[Balancer, float]:
    """The law one tick past its way from the centre to `target`, and the time."""
    law, way = _halfway(target)
    t = way.duration + 0.001
    law(t, {"ok": True, "pos": np.array(target), "vel": np.zeros(2), "bias": np.zeros(2)})
    assert law.way is None
    return law, t


def test_a_target_told_once_a_way_is_walked_goes_on_from_its_end() -> None:
    """The ball is still up to where the way's own error leaves it, and the plate leans to stop it there: that error stays the feedback's."""
    for later in (0.01, 0.2):
        law, t = _walked()
        on = _tell(law, t + later, (-40.0, 60.0), (70.0, 5.0), (60.0, -20.0))
        assert np.allclose(np.concatenate(on.at(0.0)), (80.0, 0.0, 0.0, 0.0, 0.0, 0.0), atol=1e-6)
        assert on.at(on.duration)[0] == pytest.approx((-40.0, 60.0))


@pytest.mark.parametrize("ends", ["a push", "the ball lost", "a path", "a reset", "a new way"])
def test_what_ends_a_walked_way(ends: str) -> None:
    """After each, a target is planned for from where the ball is."""
    law, t = _walked()
    ball = np.array([70.0, 5.0])
    if ends == "a push":
        ball = np.array([80.0, ON_WAY_MM + 0.5])
    elif ends == "the ball lost":
        law(t + 0.01, {"ok": False})
    elif ends == "a path":
        law.set_path(path("circle", 40.0, 4.0, 4.0, 12.0), t)
    elif ends == "a reset":
        law.reset(t)
    else:  # (one is due and none found, the ball on its target; then the ball where the walked way began, were its clock begun again)
        law.set_target((-60.0, 0.0))
        law(t + 0.01, {"ok": True, "pos": np.array([-60.0, 0.0]), "vel": np.zeros(2), "bias": np.zeros(2)})
        assert law.way is None
        ball = np.array([5.0, 5.0])
    on = _tell(law, t + 0.02, (-40.0, 60.0), ball)
    assert np.allclose(on.at(0.0)[0], ball)


def test_the_balancer_walks_the_way_and_the_score_still_reads_the_target() -> None:
    law = Balancer(K_BALL, PIVOT, 12.0, ControlSpec(plan=0.5))
    law.shape(15.0, RATE)
    est = {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2), "bias": np.zeros(2)}
    law.set_target((60.0, 0.0))
    law(0.0, est)
    law(0.001, est)
    assert law.way is not None and law.way.duration > 0.1
    assert np.allclose(
        law.goal(0.001), (60.0, 0.0)
    )  # (the trial's score judges the ball against the target, not the way)
    peak = max(float(np.linalg.norm(law.way.at(t)[2])) for t in np.linspace(0, law.way.duration, 200))
    assert peak <= 0.5 * law.a_cap * (1 + 1e-6)
    law(0.002 + law.way.duration, est)
    assert law.way is None  # walked: the fixed-target law (and its rest zone) again
    law(0.01 + law.way_t0 + 1.0, {"ok": False})
    assert law.way_due  # a ball lost is planned for anew where it is found


@pytest.mark.parametrize("v_max", [150.0, 5000.0], ids=["the way's own speed", "what the segment can stop"])
def test_a_ball_faster_than_the_way_may_be_is_never_hurried(v_max: float) -> None:
    """Taken over at the most the way allows, and that is all it allows: it only ever brakes from there, over the whole segment."""
    way = plan((0, 0), (3000, 0), (100, 0), A_MAX, J_MAX, v_max)
    assert way is not None
    _, _, v, a = _walk(way)
    assert v[:, 0].max() <= v_max * (1 + 1e-9) and v[0, 0] == v[:, 0].max()
    assert a[:, 0].max() < 1.0  # mm/s² (a start slower than it can stop speeds up first: hundreds)


def test_a_target_told_with_the_ball_far_off_its_way_is_a_new_way_from_the_ball_there_and_then() -> None:
    """At a host's clock, the law's three limits each reached: the way starts now, where the ball is, at its speed toward the new target (the
    filter's bias is no speed), and ends on it."""
    law = Balancer(0.55, PIVOT, 19.511, ControlSpec(plan=0.1, plan_jerk=0.4, plan_v=100.0))
    law.shape(18.47, 5078.0)
    _tell(law, 500.0, (60.0, 0.0), (0.0, 0.0))
    pos, vel, target = np.array([40.0, 30.0]), np.array([-30.0, 50.0]), np.array([-60.0, 40.0])
    law.set_target(target)
    law(500.3, {"ok": True, "pos": pos, "vel": vel, "bias": np.array([300.0, -200.0])})
    way = law.way
    assert way is not None
    _, p, v, a = _walk(way)
    u = (target - pos) / math.dist(target, pos)
    assert np.allclose(p[0], pos) and np.allclose(v[0], (u @ vel) * u) and np.allclose(p[-1], target, atol=1e-6)
    assert np.linalg.norm(v, axis=1).max() == pytest.approx(100.0)
    assert np.linalg.norm(a, axis=1).max() == pytest.approx(0.1 * law.a_cap)
    assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 1e-3 == pytest.approx(0.4 * law.w_cap, rel=1e-3)


@pytest.mark.parametrize("cone", [3.0, 23.2])
def test_with_a_way_planned_the_command_stays_within_its_bounds(cone: float, monkeypatch) -> None:
    monkeypatch.setattr(
        "tests.test_balancer.Balancer", lambda k, c, cone: Balancer(k, c, cone, ControlSpec(plan=1.0, plan_jerk=1.0))
    )
    law, ts, a = adversarial(cone, 0)
    dt = np.diff(ts)
    v = np.diff(a, axis=0) / dt[:, None]
    assert law.spec.plan == 1.0
    assert np.linalg.norm(a, axis=1).max() <= law.a_cap * (1 + 1e-12)
    assert np.linalg.norm(v, axis=1).max() <= law.w_cap * (1 + 1e-9)


@pytest.mark.parametrize("error", [RuckigError, ValueError])
def test_no_way_found_is_a_step_not_an_exception(error: type[Exception], monkeypatch) -> None:
    assert plan((30, 40), (5, 0), (30, 40), A_MAX, J_MAX, V_MAX) is None  # (there already)

    class Finds(Ruckig):
        def calculate(self, *_):
            raise error("no way")

    law = Balancer(K_BALL, PIVOT, 12.0)
    law.shape(15.0, RATE)
    est = {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2), "bias": np.zeros(2)}
    law.set_target((-60.0, 0.0))
    law(0.0, est)
    assert law.way is not None
    monkeypatch.setattr("control.pointplan.Ruckig", Finds)
    assert plan((0, 0), (0, 0), (60, 0), A_MAX, J_MAX, V_MAX) is None
    law.set_target((60.0, 0.0))
    for t in (0.01, 0.02, 0.03):
        law(t, est)
        assert law.way is None  # (nor the way to the target before)
    assert law.a[0] > 0  # (toward the target all the same)
