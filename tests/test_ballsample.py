"""hw/ballsample.py: the one source of unknown balls. The same seed is the same ball; every ball it returns is physical and inside the ranges
that say where they come from; a spec is the text a flag, an env var and a hub verb carry."""

import math

import pytest

from hw.ball import BALLS
from hw.ballsample import RANGES, check, is_unknown, resolve, sample_ball

SEEDS = range(400)


def test_the_same_seed_is_the_same_ball_and_another_seed_is_another():
    assert sample_ball(7) == sample_ball(7)
    assert sample_ball(7) != sample_ball(8)
    assert sample_ball(7).name == "rand:7" and resolve("rand:7") == sample_ball(7)


def test_every_sampled_ball_is_physical_and_inside_its_ranges():
    for s in SEEDS:
        b = sample_ball(s)
        check(b)
        deg = math.degrees(math.atan(b.roll_s / b.radius))
        assert RANGES["breakaway_deg"].lo - 1e-9 <= deg <= RANGES["breakaway_deg"].hi + 1e-9
        assert RANGES["radius"].lo <= b.radius <= RANGES["radius"].hi
        density = b.mass / (4 / 3 * math.pi * b.radius**3)
        assert RANGES["density"].lo * (1 - 1e-9) <= density <= RANGES["density"].hi * (1 + 1e-9)
        assert b.roll <= b.roll_s and b.mu <= b.mu_s and 0 < b.restitution < 1 and 0.4 <= b.k <= RANGES["k"].hi + 1e-9


def test_the_draws_cover_their_ranges_and_the_catalogs_balls_lie_inside_them():
    balls = [sample_ball(s) for s in SEEDS]
    deg = [math.degrees(math.atan(b.roll_s / b.radius)) for b in balls]
    assert min(deg) < 1.7 and max(deg) > 5.8  # (a sampler stuck at one value would pass the range check above)
    for name, b in BALLS.items():
        assert RANGES["radius"].lo <= b.radius <= RANGES["radius"].hi, name
        assert RANGES["density"].lo <= b.mass / (4 / 3 * math.pi * b.radius**3) <= RANGES["density"].hi, name
    assert (
        RANGES["breakaway_deg"].lo
        < math.degrees(math.atan(BALLS["tennis"].roll_s / BALLS["tennis"].radius))
        < RANGES["breakaway_deg"].hi
    )


def test_every_range_names_its_origin():
    assert all(r.origin and r.lo < r.hi for r in RANGES.values())
    assert "MEASURED" in RANGES["breakaway_deg"].origin


def test_a_spec_is_a_name_a_seed_or_a_catalog_ball_with_fields_replaced():
    assert resolve("golf") is BALLS["golf"] and not is_unknown("golf")
    b = resolve("tennis:roll_s=3e-3,mass=0.05")
    assert (
        b.roll_s == 3e-3
        and b.mass == 0.05
        and b.radius == BALLS["tennis"].radius
        and b.name == "tennis:roll_s=3e-3,mass=0.05"
        and is_unknown(b.name)
    )


@pytest.mark.parametrize(
    "spec, why",
    [
        ("bowling", "one of"),
        ("rand:x", "integer seed"),
        ("tennis:weight=1", "not field=value"),
        ("tennis:mass=heavy", "not a number"),
        ("tennis:mass=-1", "positive"),
        ("tennis:roll=1,roll_s=0.1", "rolling resistance"),
        ("tennis:restitution=1.2", "restitution"),
        ("tennis:k=1.2", "solid sphere"),
    ],
)
def test_a_spec_that_is_not_a_physical_ball_is_refused_with_why(spec: str, why: str):
    with pytest.raises(ValueError, match=why):
        resolve(spec)
