"""evals/simgap.py: the numbers of a run are what moved its ball, and the table says where the real runs lie in the simulated spread."""

import numpy as np
import pytest

from core.units import G_MM
from evals.simgap import KEYS, Trace, cover, signature, together


def rolled(gain=0.6, late=0.04, drag=100.0, push=0.0, shake=0.0, bumps=0.0, secs=24.0):
    """A ball on a tilting plate, integrated: its acceleration is gain·g·sin(tilt `late` s ago), less `drag` against its way, and `push` at 1.7 Hz or
    `bumps` along x, one every 120 mm of its way."""
    h = 0.001
    t = np.arange(0, secs, h)

    def tilt(at):
        return np.column_stack([2 * np.sin(2.9 * at), 1.6 * np.sin(4.1 * at + 1)])

    a = np.radians(tilt(t - late))
    pull = gain * G_MM * np.column_stack([np.sin(a[:, 1]), -np.sin(a[:, 0]) * np.cos(a[:, 1])])
    pull[:, 0] += push * np.sin(2 * np.pi * 1.7 * t)
    x, v, way = np.zeros((len(t), 2)), np.array([20.0, -35.0]), 0.0
    for i in range(1, len(t)):
        way += h * np.hypot(*v)
        v = v + h * (pull[i] - drag * v / max(np.hypot(*v), 5.0) + [bumps * np.sin(2 * np.pi * way / 120), 0])
        x[i] = x[i - 1] + h * v
    x -= np.linspace(0, 1, len(t))[:, None] * x[-1]  # (its slow drift off the plate: no acceleration)
    seen, tick = np.arange(0, secs, 1 / 120), np.arange(0, secs, 1 / 200)
    asked = tilt(tick) + shake * np.sin(2 * np.pi * 10 * tick)[:, None]
    xy = np.column_stack([np.interp(seen, t, c) for c in x.T])
    return Trace(seen, xy, np.zeros_like(xy), tick, asked)


def test_the_numbers_are_what_moved_the_ball():
    got = signature(rolled())
    assert got["gain"] == pytest.approx(0.6, abs=0.05)  # (the delay is read to 10 ms)
    assert got["delay_ms"] == pytest.approx(40, abs=10)
    assert got["drag"] == pytest.approx(100, abs=15)
    assert got["lean_deg"] < 0.05
    assert got["left"] < 25


def test_a_force_without_a_name_is_left_over():
    """A push of 150 mm/s² at its height is 106 rms; what 0.19 s of the ball's way still shows of it at 1.7 Hz is most of that."""
    plain, pushed = signature(rolled()), signature(rolled(push=150.0))
    assert 75 < pushed["left"] < 115 and pushed["left"] > 3 * plain["left"]


def test_a_force_that_lies_on_the_ball_comes_with_its_way():
    got = signature(rolled(bumps=150.0))
    assert got["left"] > 50 and got["left_5"] > 0.8 and got["left_60"] < -0.4


def test_a_shake_of_the_plate_is_in_its_own_band():
    plain, shaken = signature(rolled()), signature(rolled(shake=0.05))
    assert shaken["sway_6_15"] == pytest.approx(
        0.05 * 2 * np.pi * 10, rel=0.1
    )  # both axes, each 1/sqrt 2 of its height
    assert plain["sway_6_15"] < 0.1 and shaken["sway_1_3"] == pytest.approx(plain["sway_1_3"], rel=0.02)


def test_too_short_a_run_says_nothing():
    with pytest.raises(ValueError, match="too few"):
        signature(rolled(secs=1.5))


def rows(kind, values, ball="tennis"):
    return [{"from": kind, "ball": ball, "test": "G1", "numbers": dict.fromkeys(KEYS, float(v))} for v in values]


@pytest.mark.parametrize(
    ("real", "word"),
    [
        (np.linspace(2, 98, 12), "covered"),
        (np.linspace(120, 140, 12), "outside"),
        (np.linspace(48, 52, 12), "too wide"),
    ],
)
def test_the_word_of_a_number(real, word):
    table = cover([*rows("sim", range(101)), *rows("real", real), {**rows("real", [500])[0], "numbers": None}])
    assert {x["word"] for x in table.values()} == {word}
    assert table["gain"]["runs"] == 12


def test_runs_are_held_only_against_the_same_test_and_ball():
    table = cover(
        [*rows("sim", range(101)), *rows("sim", range(1000, 1101), "pingpong"), *rows("real", [1050], "pingpong")]
    )
    assert table["left"]["rank"] == pytest.approx(0.5, abs=0.01)


def test_numbers_each_seen_but_never_together_are_no_simulated_run():
    """Two numbers that rise together in every simulated run: a REAL run with one high and one low has both inside their spread, and is none of them."""
    rng = np.random.default_rng(0)

    def run(kind, a, b):
        return {
            "from": kind,
            "ball": "tennis",
            "test": "G1",
            "numbers": {**dict.fromkeys(KEYS, 1.0), "gain": a, "drag": b},
        }

    sim = [run("sim", v, v + rng.normal(0, 0.02)) for v in rng.uniform(-1, 1, 200)]
    odd, plain = [run("real", 0.8, -0.8)], [run("real", 0.5, 0.5)]
    assert cover([*sim, *odd])["gain"]["share"] == cover([*sim, *odd])["drag"]["share"] == 1
    assert together([*sim, *odd])["tennis G1"]["alike"] == 0 and together([*sim, *plain])["tennis G1"]["alike"] == 1
