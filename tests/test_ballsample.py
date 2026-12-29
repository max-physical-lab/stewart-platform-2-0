"""hw/ballsample.py: the one source of unknown balls. The same seed is the same ball; every ball it returns is physical and inside the ranges
that say where they come from; a spec is the text a flag, an env var and a hub verb carry."""

import math
from dataclasses import replace

import pytest

from hw.ball import BALLS, Ball
from hw.ballsample import OWN, RANGES, check, is_unknown, of_run, resolve, sample_ball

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
        assert b.roll <= b.radius * math.tan(math.radians(RANGES["roll_deg"].hi)) * (1 + 1e-9)
        assert b.roll <= b.roll_s and b.mu <= b.mu_s and 0 < b.restitution < 1 and 0.4 <= b.k <= RANGES["k"].hi + 1e-9
        assert RANGES["heavy_mm"].lo <= b.heavy * 1e3 <= RANGES["heavy_mm"].hi


def test_the_draws_cover_their_ranges_and_the_catalogs_balls_lie_inside_them():
    balls = [sample_ball(s) for s in SEEDS]
    deg = [math.degrees(math.atan(b.roll_s / b.radius)) for b in balls]
    assert min(deg) < 1.3 and max(deg) > 3.8  # (a sampler stuck at one value would pass the range check above)
    for name, b in BALLS.items():
        assert RANGES["radius"].lo <= b.radius <= RANGES["radius"].hi, name
        assert RANGES["density"].lo <= b.mass / (4 / 3 * math.pi * b.radius**3) <= RANGES["density"].hi, name
    assert 0.05 < sum(b.roll == b.roll_s for b in balls) / len(balls) < 0.3  # (none above its rolling resistance)
    held = math.degrees(math.atan(BALLS["tennis"].breakaway / BALLS["tennis"].radius))
    assert RANGES["breakaway_deg"].lo < held < RANGES["breakaway_deg"].hi
    assert (
        RANGES["roll_deg"].lo
        < math.degrees(math.atan(BALLS["tennis"].roll / BALLS["tennis"].radius))
        < RANGES["roll_deg"].hi
    )


def test_some_balls_are_smooth_some_round_and_some_softer_and_more_uneven_than_the_tennis_ball():
    balls, tennis = [sample_ball(s) for s in SEEDS], BALLS["tennis"]
    assert 0.1 < sum(b.give == 0 for b in balls) / len(balls) < 0.3
    assert 0.1 < sum(b.relief == 0 for b in balls) / len(balls) < 0.3
    assert any(b.give == 0 and b.relief == 0 for b in balls)
    assert max(b.give for b in balls) > 1.8 * tennis.give and max(b.relief for b in balls) > 1.4 * tennis.relief
    assert (
        0.1 < sum(b.steep == 0 for b in balls) / len(balls) < 0.4 and max(b.steep for b in balls) > 1.2 * tennis.steep
    )
    assert min(b.relief_len for b in balls) < tennis.relief_len < max(b.relief_len for b in balls)
    assert len({b.relief_seed for b in balls}) == len(balls)
    assert all(b.give == b.relief == b.steep == 0 for b in (BALLS["golf"], BALLS["pingpong"]))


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
    for one in ("golf", "pingpong"):  # (without a breakaway of its own: roll_s 0)
        assert resolve(f"{one}:mass=0.04").breakaway == BALLS[one].roll
    heavy = resolve("pingpong:heavy=0.00044")
    assert heavy.heavy == 0.00044 and heavy.radius == BALLS["pingpong"].radius and is_unknown(heavy.name)


@pytest.mark.parametrize("name", OWN)
def test_the_bench_ball_of_a_study_is_the_bench_ball_with_what_was_measured_to_differ_drawn_a_run(name: str):
    own, base = OWN[name], BALLS[name]

    def said(b: Ball) -> dict[str, float]:
        deg = {"roll_deg": b.roll / b.radius, "relief_deg": b.relief}
        plain = {"steep_share": b.steep_share, "heavy_mm": b.heavy * 1e3}
        return {k: math.degrees(math.atan(x)) for k, x in deg.items()} | plain

    balls = [resolve(of_run(name, s)) for s in range(40)]
    for key, r in own.items():
        got, near = [said(b)[key] for b in balls], 0.2 * (r.hi - r.lo)
        assert r.lo <= min(got) < r.lo + near and r.hi - near < max(got) <= r.hi, key
        assert "MEASURED" in r.origin, key
    assert len({b.relief_seed for b in balls}) == 40, "another place of its surface under it every time"
    same = {k: getattr(base, k) for k in ("name", "roll", "relief", "steep_share", "heavy", "relief_seed")}
    for b in balls:
        assert replace(b, **same) == base
        assert all(said(b)[k] == said(base)[k] for k in said(b).keys() - own.keys())
    assert resolve(f"{name}:draw=7") == resolve(of_run(name, 7)) and resolve(f"{name}:draw=7,relief=0").relief == 0


def test_the_tennis_ball_of_the_catalog_is_one_of_those_drawn():
    own, b = OWN["tennis"], BALLS["tennis"]
    said = {
        "roll_deg": math.degrees(math.atan(b.roll / b.radius)),
        "relief_deg": math.degrees(math.atan(b.relief)),
        "steep_share": b.steep_share,
    }
    assert said.keys() == own.keys() and all(r.lo < said[k] < r.hi for k, r in own.items())


@pytest.mark.parametrize("spec", ["tennis:relief=0", "golf", "rand:3"])
def test_a_ball_named_whole_is_the_same_in_every_run_of_a_study(spec: str):
    assert of_run(spec, 0) == of_run(spec, 5) == spec
    assert of_run("rand", 5) == "rand:5"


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
        ("tennis:give=-1e-3", "give"),
        ("tennis:relief=-0.01", "relief"),
        ("tennis:relief_len=0", "relief_len"),
        ("tennis:steep=-0.01", "steep"),
        ("tennis:steep_len=0", "steep_len"),
        ("tennis:steep_share=1.2", "steep_share"),
        ("tennis:draw=1.5", "not a seed"),
        ("tennis:draw=-1", "not a seed"),
        ("golf:draw=1", "nothing of golf was measured"),
    ],
)
def test_a_spec_that_is_not_a_physical_ball_is_refused_with_why(spec: str, why: str):
    with pytest.raises(ValueError, match=why):
        resolve(spec)
