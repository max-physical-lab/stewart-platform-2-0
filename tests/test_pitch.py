"""The pitcher (host/world/pitch.py, host/world/launch.py, host/world/world.py): the drag
launch lands on its aim, from any height and direction; non-physical input
is refused, nothing the host could not catch is."""

from itertools import pairwise
import math

import numpy as np
import pytest

from hw.ball import BALLS
from plant.hit import PARTS
from plant.plant import Plant
from hw.flight import crossing, fly, terminal
from host.world import launch, pitch, world


@pytest.fixture(scope="module")
def plant():
    return Plant("golf")


def _lands(H, v, T, ball, spin=None):
    """Where a fine (1 ms) flight from H at v comes down through T's height: m off T."""
    t, p, vv = fly(H, v, ball, dt=1e-3, t_max=30, z_stop=T[2] - 0.01, spin=spin)
    return float(np.linalg.norm(crossing(t, p, vv, T[2])["p"][0] - T))


CASES = [  # mode, value, hand (m), kwargs
    ("speed", 10.0, [3, 0, 1.2], {}),
    ("speed", 10.0, [3, 0, 1.2], {"high": True}),
    ("speed", 30.0, [8, 0, 0.5], {}),
    ("speed", 5.0, [0.02, 0.01, 5.2], {}),
    ("elevation", -30.0, [3, 0, 2.0], {}),
    ("elevation", 45.0, [3, 1, 1.5], {}),
    ("time", 1.0, [2, -1, 1.0], {}),
    ("time", 0.5, [0.02, 0.01, 1.2], {}),
    ("apex", 3.0, [4, 0, 1.0], {}),
    ("speed", 8.0, [3, 0, 1.2], {"spin": np.array([0, 0, 200.0])}),
]


@pytest.mark.parametrize("name", ["golf", "pingpong"])
@pytest.mark.parametrize("mode,value,H,kw", CASES)
def test_the_launch_lands_on_its_aim_with_drag(name, mode, value, H, kw):
    ball, T = BALLS[name], np.array([0.02, 0.01, 0.2])
    v, miss = launch.solve(np.array(H, float), T, mode, value, ball, **kw)
    assert miss < launch.TOL
    assert _lands(np.array(H, float), v, T, ball, kw.get("spin")) < 1e-3  # the 1 ms flight agrees within 1 mm
    s = np.linalg.norm(v)
    if mode == "speed":
        assert s == pytest.approx(value, rel=1e-9)
        assert (v[2] > 0) == kw.get("high", False) or H[0] > 1  # from right above: down, or up and back
    if mode == "elevation":
        assert math.degrees(math.atan2(v[2], np.hypot(*v[:2]))) == pytest.approx(value, abs=1e-6)


def test_drag_matters_and_a_lob_flies_longer():
    """The drag-free speed falls short with drag (ping-pong: far short), and the two speed branches differ."""
    T, H = np.array([0.0, 0.0, 0.2]), np.array([4.0, 0.0, 1.2])
    guess = launch._guess("elevation", 20.0, 4.0, -1.0, False)
    assert guess is not None
    free = guess[0]
    for name, more in (("golf", 1.005), ("pingpong", 1.1)):  # drag needs more speed: golf ~1 %, ping-pong far more
        assert np.linalg.norm(launch.solve(H, T, "elevation", 20.0, BALLS[name])[0]) > free * more
    t_lo = launch.solve(H, T, "speed", 9.0, BALLS["golf"])[0]
    t_hi = launch.solve(H, T, "speed", 9.0, BALLS["golf"], high=True)[0]
    assert t_hi[2] > t_lo[2] + 3  # the lob goes up


@pytest.mark.parametrize(
    "mode,value,H,why",
    [
        ("speed", 2.0, [8, 0, 0.5], "out of reach"),
        ("elevation", -60.0, [8, 0, 0.5], "out of reach"),
        ("apex", 0.3, [4, 0, 1.0], "apex"),
        ("elevation", 30.0, [0.0, 0.0, 1.0], "straight above"),
        ("nope", 1.0, [1, 0, 1], "one of"),
    ],
)
def test_no_launch_is_refused(mode, value, H, why):
    with pytest.raises(ValueError, match=why):
        launch.solve(np.array(H, float), np.array([0.0, 0.0, 0.2]), mode, value, BALLS["golf"])


@pytest.mark.parametrize(
    "msg,why",
    [
        ({"p": [0, 0, 500], "v": [0, 0, float("nan")]}, "3 numbers"),
        ({"p": [0, 0], "v": [0, 0, 0]}, "3 numbers"),
        ({"p": [0, 0, 500], "v": [0, 0, True]}, "3 numbers"),
        ({"p": [0, 0, 500], "v": [9e4, 0, 0]}, "above 80"),
        ({"p": [0, 0, 5e4], "v": [0, 0, 0]}, "30 m"),
        ({"p": [4e4, 0, 500], "v": [0, 0, 0]}, "30 m"),
        ({"p": [400, 0, -200], "v": [0, 0, 0]}, "under the table"),
        ({"p": [0, 0, 500], "v": [0, 0, 0], "spin": [0, 0, 5000]}, "spin"),
        ({"aim": [0, 0], "height": 1000, "speed": 3000, "time": 1}, "one of"),
        ({"aim": [0, 0], "height": 1000, "distance": 2000}, "from the side"),
        ({"aim": [0, 0], "height": -5}, "height"),
        ({"aim": [0, 0], "height": "5"}, "height"),
        ({"aim": [900, 0], "height": 100}, "edge"),
        ({"aim": [0, 0], "height": 100, "speed": 0}, "speed"),
        ({"aim": [0, 0], "height": 100, "time": 0}, "time"),
        ({"aim": [0, 0], "height": 100, "time": 1, "arc": "mid"}, "arc"),
        ({}, "give p and v"),
    ],
)
def test_non_physical_input_is_refused(plant, msg, why):
    with pytest.raises(ValueError, match=why):
        pitch.release(plant, msg)


def test_aimed_releases_and_the_verified_label(plant):
    rel, aim = pitch.release(plant, {"aim": [30, -20], "height": 1000})  # a drop from 1 m: straight down from rest
    T = pitch.touching(plant, (30, -20))
    assert aim is not None
    assert np.allclose(rel.p, T + [0, 0, 1000]) and not rel.v.any() and aim["miss"] == 0
    rel, _ = pitch.release(plant, {"aim": [0, 0], "height": 2000, "speed": "terminal"})
    assert rel.v[2] == pytest.approx(-terminal(plant.ball) * 1e3) and np.hypot(*rel.v[:2]) < 1e-6
    rel, aim = pitch.release(plant, {"aim": [10, 10], "height": 500, "azimuth": 90, "distance": 3000, "speed": 9000})
    assert aim is not None
    assert rel.p[1] == pytest.approx(T[1] + 30 + 3000, abs=1) and aim["miss"] < 0.25
    drop = pitch.release(plant, {"xy": [30, 20], "height": 25, "v": [50, -50]})[0]
    assert pitch.verified(plant, drop)
    for beyond in (
        {"xy": [80, 0], "height": 25, "v": [0, 0]},
        {"xy": [0, 0], "height": 300, "v": [0, 0]},
        {"xy": [0, 0], "height": 25, "v": [150, 0]},
    ):
        assert not pitch.verified(plant, pitch.release(plant, beyond)[0])  # beyond Balance's drops: labelled, thrown
    assert not pitch.verified(plant, rel)


def test_describe_predicts_the_arc_down_to_the_table(plant):
    rel, aim = pitch.release(plant, {"aim": [0, 0], "height": 1500, "azimuth": 0, "distance": 2500, "elevation": 20})
    d = pitch.describe(plant, rel, aim)
    assert d["landing"]["onPlate"] and np.hypot(*d["landing"]["xy"]) < 1.0
    assert d["arc"][0][1:] == pytest.approx(rel.p.tolist(), abs=0.1) and d["arc"][-1][3] < plant.table * 1e3 + 25
    assert all(b[0] > a[0] for a, b in pairwise(d["arc"]))
    miss = pitch.describe(plant, *pitch.release(plant, {"p": [2000, 0, 500], "v": [0, 3000, 0]}))
    assert miss["landing"] is None or not miss["landing"]["onPlate"]


def test_a_throw_lets_go_and_a_release_inside_the_plate_is_refused(plant):
    rng = np.random.default_rng(0)
    info = world.ball(plant, None, rng, "throw", {"p": [1000, 0, 800], "v": [-2000, 0, 1000], "spin": [0, 10, 0]})
    b = plant.ball_state()
    assert info is not None
    assert np.allclose(b["world"], [1000, 0, 800]) and np.allclose(b["world_vel"], [-2000, 0, 1000])
    assert np.allclose(b["spin"], [0, 10, 0], atol=1e-6) and info["speed"] == pytest.approx(
        math.hypot(2000, 1000), abs=0.1
    )
    plant.run(plant.s + 20)  # in flight far out: the parts out of the world (plant/hit.py)
    plant.flush()  # MuJoCo at the clock (a throw flushes before it keeps the state: plant/macro.py)
    was, contact = plant.ball_state()["world"], plant.contact()
    inside = pitch.touching(plant, (0, 0)) - [0, 0, 10]
    with pytest.raises(ValueError, match="inside the machine"):
        world.ball(plant, None, rng, "throw", {"p": inside.tolist(), "v": [0, 0, 0]})
    assert np.allclose(plant.ball_state()["world"], was)  # as it was, its contact state too
    assert (
        (plant.hits == contact[0]).all()
        and contact[0][3] == 0
        and not (plant.m.geom_contype[plant.world.px[0]] & PARTS).any()
    )  # the parts out of the ball's world
    plant.park_ball()
    with pytest.raises(ValueError, match="inside the machine"):
        world.ball(plant, None, rng, "throw", {"p": inside.tolist(), "v": [0, 0, 0]})
    assert not plant.placed
    before = plant.d.qpos.copy()
    world.preview(plant, {"aim": [0, 0], "height": 5000})
    assert not plant.placed and (plant.d.qpos == before).all()


@pytest.mark.parametrize(
    "name,mode,value,H,kw",
    [
        ("golf", "elevation", 89.9, [30, 0, 1.0], {}),
        ("pingpong", "speed", 8.0, [3, 0, 1.2], {"spin": np.array([0, 0, 1000.0])}),
        ("pingpong", "time", 10.0, [0.0, 0.0, 30.0], {}),
    ],
)
def test_an_unreachable_aim_is_refused_quickly(name, mode, value, H, kw, monkeypatch):
    """The solver does not wander off (a launch past v_max, flights that overflow): at most ITERS
    batched flights, none longer than its t_max (counted, not timed: wall time swings with load)."""
    flown = []
    real = launch._flights
    monkeypatch.setattr(launch, "_flights", lambda *a: flown.append(r := real(*a)) or r)
    try:
        v, miss = launch.solve(np.array(H, float), np.array([0.0, 0.0, 0.2]), mode, value, BALLS[name], **kw)
        assert np.linalg.norm(v) <= 80 + 1e-9 and miss < launch.TOL
    except ValueError as e:
        assert "no launch" in str(e) or "out of reach" in str(e)
    t_max = (value if mode == "time" else 30.0) + launch.SOLVER_DT
    assert len(flown) <= launch.ITERS and all(f[0].shape[-1] <= t_max / launch.SOLVER_DT + 2 for f in flown)


def _solved_speeds(H, T, ball):
    """(v, miss) for each speed the solver solves; the ones it refuses are skipped. None solved is a failure: a check
    that compares nothing must not pass."""
    solved = []
    for s in (6.6, 6.7, 7.0):
        try:
            solved.append((s, *launch.solve(H, T, "speed", s, ball)))
        except ValueError:
            continue
    assert solved, "the solver refused every speed (6.6, 6.7, 7.0): nothing was checked"
    return solved


def test_the_miss_returned_is_the_flown_one_near_the_longest_reach():
    H, T, ball = np.array([5.0, 0, 1.0]), np.array([0.0, 0, 0.2]), BALLS["golf"]
    for _s, v, miss in _solved_speeds(H, T, ball):
        assert _lands(H, v, T, ball) < miss + 3e-4  # the flown miss (1 ms steps), not one predicted past it


def test_refusing_every_speed_fails_the_check(monkeypatch):
    def refused(*_a, **_k):
        raise ValueError("no launch")

    monkeypatch.setattr(launch, "solve", refused)
    with pytest.raises(AssertionError, match="nothing was checked"):
        _solved_speeds(np.array([5.0, 0, 1.0]), np.array([0.0, 0, 0.2]), BALLS["golf"])
