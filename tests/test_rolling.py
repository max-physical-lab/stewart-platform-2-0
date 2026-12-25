"""The ball's breakaway and rolling resistance (plant/rolling.py): a ball laid on the plate stays put under a tilt its kinetic resistance
alone would not hold, leaves at the breakaway slope, rolls on against the kinetic one; one that stops holds its breakaway and no harder
however long it has lain; one that turns back is pulled back at first (its give); its unevenness is a slope that belongs to the ball; and
the kernel does it as the Python plant does. The plate stays level in the machine; the world's gravity tilts."""

import math
from dataclasses import replace

import numpy as np
import pytest

from hw.ball import BALLS, Ball
from plant import rolling
from plant.apart import Apart
from plant.plant import Plant
from plant.rolling import AGE, AX, AY, STATE
from tests.helpers import bits

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)

BALL = BALLS["tennis"]
# alone, without give or relief; its numbers are the tests' own, not the bench ball's
STIFF = replace(BALL, name="stiff", give=0.0, relief=0.0, roll=6e-4, roll_s=4.2e-3)
ROUND = replace(BALL, name="round", relief=0.0)
HOLDS = math.degrees(math.atan(STIFF.breakaway / STIFF.radius))
ROLLS = math.degrees(math.atan(STIFF.roll / STIFF.radius))
UNEVEN = math.degrees(math.atan(BALL.relief))


def tilt(p: Plant, deg: float) -> None:
    p.flush()
    p.m.opt.gravity[:] = [9.81 * math.sin(math.radians(deg)), 0, -9.81 * math.cos(math.radians(deg))]


def lean(p: Plant, deg: float) -> None:
    """From level to `deg` in 0.2 s, as a plate leans: a step would swing the bristle's spring past what it comes to rest at."""
    for k in range(1, 41):
        tilt(p, deg * k / 40)
        p.advance(p.t + 0.005)


def held(ball: Ball = STIFF) -> Plant:
    """The machine holding pose 0, its parts apart: it stands still in every test here, so their contacts are not searched for.
    The plate is rigid on its legs: the ball's own resistance is what is measured, not how the plate gives under it."""
    p = Plant(ball, give=None)
    p.advance(0.3)
    Apart(p).look()
    return p


def resting(ball: Ball = STIFF) -> Plant:
    p = held(ball)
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
    assert abs(x2 - x1) < 0.01 and abs(v) < 0.01 and p.hits[AGE] > 3.0


@pytest.mark.parametrize(
    "ball,within", [(STIFF, 0.25), (ROUND, 0.2)]
)  # (STIFF breaks loose 0.18 deg past HOLDS: at full hold it must first slip the age away over WAY to move 3 mm; ROUND's hold is small)
def test_a_slow_tilt_breaks_it_loose_at_the_breakaway_slope(ball, within):
    p, holds = resting(ball), math.degrees(math.atan(ball.breakaway / ball.radius))
    deg, x0 = holds - 0.5, along(p, 0.0)[0]
    lean(p, deg)
    while along(p, 0.05)[0] - x0 < 3.0 and deg < holds + 1:
        deg += 0.01  # 0.2 deg/s
        tilt(p, deg)
    assert deg == pytest.approx(holds, abs=within) and p.hits[AGE] < 0.1


@pytest.mark.parametrize("deg,v0", [(0.0, 240.0), (HOLDS - 0.6, 40.0)])
def test_a_rolling_ball_is_resisted_by_the_kinetic_slope(deg, v0):
    p = held()
    tilt(p, deg)
    p.place_ball((-50, 0), 0.0, (v0, 0, 0))
    _, a = along(p, 0.1)
    _, b = along(p, 0.3)
    want = (
        9810 * (math.sin(math.radians(deg)) - STIFF.roll / STIFF.radius * math.cos(math.radians(deg))) / (1 + STIFF.k)
    )
    assert (b - a) / 0.3 == pytest.approx(want, rel=0.03)


def test_a_ball_that_turns_back_does_not_stay_where_it_turned():
    """REAL, hunting about its target on 12-24 (c to f): of 128 stops 124 went on within 0.1 s, the plate leaning 2 to 4 deg."""
    p = held()
    tilt(p, 2.5)
    p.place_ball((0, 0), 0.0, (-40.0, 0, 0))
    turned = next(x for x in (along(p, 0.01) for _ in range(60)) if x[1] >= 0)[0]
    assert along(p, 0.3)[0] - turned > 3.0


@pytest.mark.parametrize("lain", [0.15, 2.0])
def test_the_hold_does_not_grow_with_how_long_it_has_lain(lain):
    for deg, stays in ((HOLDS - 0.4, True), (HOLDS + 0.4, False)):
        p = held()
        p.place_ball((0, 0), 0.0, (30.0, 0, 0))
        while p.hits[AGE] < lain:
            p.advance(p.t + 0.01)
        x0 = along(p, 0.0)[0]
        lean(p, deg)
        assert (along(p, 0.3)[0] - x0 < 0.1) is stays, deg


@pytest.mark.parametrize("rolls,stays,deg", [(0.02, True, 5.0), (3.0, False, HOLDS + 1.0)])
def test_a_ball_loses_the_hold_of_its_rest_as_it_rolls_not_at_the_first_slip(rolls, stays, deg):
    """REAL, 12-25: rocked by 3 deg about a lean of 4.6 deg for 2.5 s, the ball moved to and fro by a millimetre and did not leave.
    The forcing lean is past the breakaway slope in the 3 mm case: at full hold (7.1 deg) a 5 deg lean no longer moves it at all."""
    p = held()
    p.place_ball((0, 0), 0.0, (30.0, 0, 0))
    while p.hits[AGE] < 5.0:
        p.advance(p.t + 0.01)
    x0 = along(p, 0.0)[0]
    tilt(p, deg)
    while along(p, 0.001)[0] - x0 < rolls:
        pass
    tilt(p, 2.8)
    x1 = along(p, 0.1)[0]
    assert (along(p, 0.3)[0] - x1 < 0.1) is stays


def back(ball: Ball, v0: float) -> tuple[float, float]:
    """mm: how far a ball sent off at v0 mm/s goes, and how much of it it comes back by itself."""
    p = held(ball)
    p.place_ball((0, 0), 0.0, (v0, 0, 0))
    far = max(along(p, 0.005)[0] for _ in range(100))
    x, _ = along(p, 0.5)
    assert abs(along(p, 0.3)[0] - x) < 0.02  # (it rests)
    return far, far - x


@pytest.mark.parametrize("v0", [12.0, 60.0])
def test_the_give_pulls_a_ball_that_stops_back(v0):
    """REAL, the ball swinging about a target on 12-24: pulled back as by a spring, the weaker the wider it swings (docs/simulation.md)."""
    far, some = back(ROUND, v0)
    assert min(0.3 * far, 0.6 * BALL.give * 1e3) < some < BALL.give * 1e3
    assert back(STIFF, v0)[1] < 0.05


def norm(v: np.ndarray) -> np.ndarray:
    return np.linalg.norm(v, axis=1)


def surface(c: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The relief's waves and the steep places in a ball's constants, a row each."""
    n = rolling.SROW * int(c[rolling.STEEPS - rolling.FS])
    c = c[rolling.RELIEF - rolling.FS :]
    return c[: len(c) - n].reshape(-1, rolling.ROW), c[len(c) - n :].reshape(-1, rolling.SROW)


def height(p: Plant) -> float:
    """m: the relief at the point the ball stands on (plate level), from the constants the kernel reads."""
    assert p.ball
    at = -p.ball.radius * p.d.body("ball").xmat.reshape(3, 3)[2]
    w, steep = surface(p.world.consts[0][rolling.FS :])
    pits = -steep[:, 3] * p.ball.steep_len * np.exp(0.5 - 0.5 * (norm(at - steep[:, :3]) / p.ball.steep_len) ** 2)
    return float(w[:, 4] @ np.cos(w[:, :3] @ at + w[:, 3]) + pits.sum())


@pytest.mark.parametrize("steep", [0.0, 0.07])
def test_the_relief_gives_back_what_it_takes_and_turns_with_the_ball(steep):
    """½m(1+k)v² + N·h stays: h read off the ball's own surface, so a force of the place on the plate would not keep it."""
    b = replace(ROUND, name="uneven", roll=0.0, roll_s=0.0, give=0.0, relief=0.028, steep=steep)
    p = held(b)
    p.place_ball((0, 0), 0.0, (150.0, 60.0, 0))
    p.advance(p.t + 0.15)  # (put down without spin, it slips at first)
    rows = []
    for _ in range(100):
        p.advance(p.t + 0.004)
        rows.append((0.5 * (1 + b.k) * np.sum((p.ball_state()["vel"][:2] / 1e3) ** 2), 9.81 * height(p)))
    kin, pot = np.array(rows).T
    assert np.ptp(pot) > 1e-3 and np.ptp(kin + pot) < 0.05 * np.ptp(pot)


def test_a_heavy_side_pulls_by_its_height_and_no_harder_than_its_weight_over_the_rolling_ball():
    """h = heavy·(side·up) in the same height as the relief: a ball laid with its heavy side sideways accelerates at
    g·heavy/(r(1+k)) toward it, and rolling on, ½m(1+k)v² + N·h stays (a force of the place would not keep it)."""
    for seed in range(50):
        b = replace(
            BALLS["pingpong"],
            name="heavy",
            roll=0.0,
            roll_s=0.0,
            give=0.0,
            relief=0.0,
            heavy=4.4e-4,
            relief_seed=float(seed),
        )
        side = rolling.constants(b)[-3:] * b.radius / b.heavy
        if np.hypot(side[0], side[1]) > 0.9:
            break
    assert np.linalg.norm(side) == pytest.approx(1.0)
    p = held(b)
    p.place_ball((0, 0))
    p.advance(p.t + 0.01)
    pulled = p.ball_state()["vel"][:2] / 0.01
    want = 9810 * b.heavy / (b.radius * (1 + b.k)) * side[:2]
    assert pulled == pytest.approx(want, rel=0.15)
    p = held(b)
    p.place_ball((0, 0), 0.0, (150.0, 60.0, 0))
    p.advance(p.t + 0.15)  # (put down without spin, it slips at first)
    rows = []
    for _ in range(100):
        p.advance(p.t + 0.004)
        up_in_ball = p.d.body("ball").xmat.reshape(3, 3)[2]
        rows.append(
            (
                0.5 * (1 + b.k) * np.sum((p.ball_state()["vel"][:2] / 1e3) ** 2),
                9.81 * b.heavy * float(side @ up_in_ball),
            )
        )
    kin, pot = np.array(rows).T
    assert np.ptp(pot) > 1e-3 and np.ptp(kin + pot) < 0.05 * np.ptp(pot)


def test_the_reliefs_slope_is_the_balls_and_its_seed_is_another_ball():
    rng, rows = np.random.default_rng(0), []
    for seed in range(40):
        w, _ = surface(rolling.constants(replace(BALL, relief_seed=seed)))
        n = rng.normal(size=(50, 3))
        n /= np.linalg.norm(n, axis=1)[:, None]
        g = -(w[:, 4] * np.sin(n * BALL.radius @ w[:, :3].T + w[:, 3])) @ w[:, :3]
        rows.append(np.linalg.norm(g - (g * n).sum(1)[:, None] * n, axis=1))
    assert math.sqrt(np.mean(np.square(rows)) / 2) == pytest.approx(BALL.relief, rel=0.1)
    assert len(rolling.constants(ROUND)) == rolling.RELIEF - rolling.FS


def test_the_steep_places_take_their_share_of_the_ball_and_are_as_steep_as_said():
    rng, slopes = np.random.default_rng(0), []
    for seed in range(20):
        b = replace(BALL, relief_seed=seed, steep=0.07, steep_share=0.1, steep_len=3e-3)
        _, s = surface(rolling.constants(b))
        assert norm(s[:, :3]) == pytest.approx(b.radius) and (s[:, 3] > 0).any() and (s[:, 3] < 0).any()
        at = rng.normal(size=(500, 3))
        d = b.radius * (at / norm(at)[:, None])[:, None] - s[None, :, :3]
        far = (d**2).sum(-1, keepdims=True) / b.steep_len**2
        slopes.append(norm((s[None, :, 3:] * d / b.steep_len * np.exp(0.5 - 0.5 * far)).sum(1)))
    assert np.quantile(slopes, 0.995) == pytest.approx(0.07, rel=0.15)
    assert np.mean(np.array(slopes) > 0.035) == pytest.approx(0.1, rel=0.2)
    assert not len(surface(rolling.constants(replace(BALL, relief=0.0, steep=0.07)))[1]), "round is round"


def test_the_kernel_breaks_loose_and_rolls_as_the_python_step_does():
    ref, fast = Plant("tennis", fast=False), Plant("tennis")
    for p in (ref, fast):
        p.place_ball((10, 0))
        tilt(p, 0.0)
    for n in range(400):
        for p in (ref, fast):
            tilt(p, min(n * 0.05, HOLDS + 4 * UNEVEN))
        for _ in range(7):
            ref.step()
        fast.run(fast.s + 7)
        for name in ("qpos", "qvel", "xfrc_applied"):
            assert bits(getattr(ref.d, name), getattr(fast.d, name)), (n, name)
        assert bits(ref.hits, fast.hits), n
    assert fast.hits[AGE] < 0.1 and np.linalg.norm(fast.ball_state()["pos"][:2]) > 13


def test_parking_the_ball_forgets_where_it_stuck():
    p = resting()
    assert p.hits[STATE] == 1
    p.park_ball()
    assert p.hits[STATE] == 0


def test_a_ball_that_leaves_the_plate_forgets_where_it_stuck():
    """The off-plate branch of rolling.apply (the header: "the anchor is forgotten"), not park_ball's reset (#744)."""
    p = resting()
    assert p.hits[STATE] == 1
    p.release_ball((0.0, 0.0, 600.0), (0.0, 0.0, 0.0))  # (in the air above the plate)
    p.hits[STATE], p.hits[AX], p.hits[AY] = 1, 0.0, 0.0  # (its old anchor, as if the release had not cleared it)
    p.advance(p.t + 0.01)
    assert p.hits[STATE] == 0.0
