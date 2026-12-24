"""The ball's breakaway and rolling resistance (plant/rolling.py): a resting ball stays put under a tilt its kinetic resistance
alone would not hold, leaves at the breakaway slope, rolls on against the kinetic one, and the kernel does it as the Python plant
does. The plate stays level in the machine; the world's gravity tilts."""

import math

import numpy as np
import pytest

from hw.ball import BALLS
from plant.apart import Apart
from plant.plant import Plant
from plant.rolling import AX, AY, SLIDING, STATE, STUCK
from tests.helpers import bits

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)

BALL = BALLS["tennis"]
HOLDS = math.degrees(math.atan(BALL.breakaway / BALL.radius))
ROLLS = math.degrees(math.atan(BALL.roll / BALL.radius))


def tilt(p: Plant, deg: float) -> None:
    p.flush()
    p.m.opt.gravity[:] = [9.81 * math.sin(math.radians(deg)), 0, -9.81 * math.cos(math.radians(deg))]


def held() -> Plant:
    """The machine holding pose 0, its parts apart: it stands still in every test here, so their contacts are not searched for."""
    p = Plant("tennis")
    p.advance(0.3)
    Apart(p).look()
    return p


def resting() -> Plant:
    p = held()
    p.place_ball((0, 0))
    p.advance(p.t + 0.5)
    return p


def along(p: Plant, seconds: float) -> tuple[float, float]:
    p.advance(p.t + seconds)
    s = p.ball_state()
    return float(s["pos"][0]), float(s["vel"][0])


def test_a_resting_ball_does_not_move_or_creep_below_the_breakaway_slope():
    assert ROLLS + 0.8 < HOLDS  # the band between them is what the test is about
    p = resting()
    tilt(p, ROLLS + 0.8)
    x1, _ = along(p, 0.5)
    x2, v = along(p, 3.0)
    assert abs(x2 - x1) < 0.01 and abs(v) < 0.01 and p.hits[STATE] == STUCK


def test_a_slow_tilt_breaks_it_loose_at_the_breakaway_slope():
    p = resting()
    deg, x0 = HOLDS - 0.5, along(p, 0.0)[0]
    while along(p, 0.05)[0] - x0 < 3.0 and deg < HOLDS + 1:
        deg += 0.01  # 0.2 deg/s
        tilt(p, deg)
    assert deg == pytest.approx(HOLDS, abs=0.1) and p.hits[STATE] == SLIDING


@pytest.mark.parametrize("deg,v0", [(0.5, 120.0), (HOLDS - 0.6, 40.0), (HOLDS + 0.5, 0.0)])
def test_a_rolling_ball_is_resisted_by_the_kinetic_slope(deg, v0):
    p = held()
    tilt(p, deg)
    p.place_ball((0, 0), 0.0, (v0, 0, 0))
    _, a = along(p, 0.1)
    _, b = along(p, 0.3)
    want = 9810 * (math.sin(math.radians(deg)) - BALL.roll / BALL.radius * math.cos(math.radians(deg))) / (1 + BALL.k)
    assert (b - a) / 0.3 == pytest.approx(want, rel=0.02)


def test_the_kernel_breaks_loose_and_rolls_as_the_python_step_does():
    ref, fast = Plant("tennis", fast=False), Plant("tennis")
    for p in (ref, fast):
        p.place_ball((10, 0))
        tilt(p, 0.0)
    for n in range(400):
        for p in (ref, fast):
            tilt(p, min(n * 0.02, HOLDS + 0.3))
        for _ in range(7):
            ref.step()
        fast.run(fast.s + 7)
        for name in ("qpos", "qvel", "xfrc_applied"):
            assert bits(getattr(ref.d, name), getattr(fast.d, name)), (n, name)
        assert bits(ref.hits, fast.hits), n
    assert fast.hits[STATE] == SLIDING and np.linalg.norm(fast.ball_state()["pos"][:2]) > 13


def test_parking_the_ball_forgets_where_it_stuck():
    p = resting()
    assert p.hits[STATE] == STUCK
    p.park_ball()
    assert p.hits[STATE] == 0


def test_a_ball_that_leaves_the_plate_forgets_where_it_stuck():
    """The off-plate branch of rolling.apply (the header: "the anchor is forgotten"), not park_ball's reset (#744)."""
    p = resting()
    assert p.hits[STATE] == STUCK
    p.release_ball((0.0, 0.0, 600.0), (0.0, 0.0, 0.0))  # (in the air above the plate)
    p.hits[STATE], p.hits[AX], p.hits[AY] = STUCK, 0.0, 0.0  # (its old anchor, as if the release had not cleared it)
    p.advance(p.t + 0.01)
    assert p.hits[STATE] == 0.0
