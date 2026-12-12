"""The hand on the simulated machine as the emulator runs it (host/world/world.py, host/emu/camwire.py; in this process:
tests/simworld.py): a throw that misses falls to the table and is taken out of the world; a drop that is not one and a throw
out of reach are refused and change nothing; the dice drop one of Balance's verified drops. (What the pages are told:
tests/test_emuworld.py.)"""

import numpy as np
import pytest

from tests.simworld import World


@pytest.fixture(scope="module")
def world():
    w = World(seed=0)
    w.advance(0.2)
    return w


def test_a_throw_that_misses_falls_to_the_table_and_is_taken_out_of_the_world(world):
    w = world
    t0 = w.plant.t
    w.ball("throw", p=[3000, 0, 400], v=[0, 0, 0])
    fell = None
    for _ in range(120):  # 0.4 m above the plate top, the table ~0.27 m below it: ~0.37 s
        w.advance(0.005)
        if not w.plant.placed:  # it reached the table (host/world/world.py fell, in the camera wire's pump)
            fell = w.plant.t
            break
    assert fell is not None and 0.3 < fell - t0 < 0.4


@pytest.mark.parametrize(
    "aim",
    [
        {"xy": [0, 0], "height": 25, "hieght": 30},
        {"xy": [0, 0], "height": "25", "v": [0, 0]},
        {"xy": [0, float("nan")], "height": 25, "v": [0, 0]},
        {"xy": [0, 0, 0], "height": 25, "v": [0, 0]},
        {"xy": [0, 0], "height": True, "v": [0, 0]},
    ],
)
def test_a_drop_that_is_not_one_is_refused(world, aim):  # one beyond Balance's verified drops goes (the dice, below)
    with pytest.raises(ValueError):
        world.ball("drop", **aim)


def test_a_throw_out_of_reach_is_refused_and_changes_nothing(world):
    with pytest.raises(ValueError, match="out of reach"):
        world.ball("preview", aim=[0, 0], height=100, distance=8000, speed=2000)
    before = world.plant.d.qpos.copy()
    with pytest.raises(ValueError):
        world.ball("throw", p=[0, 0, 1e6], v=[0, 0, 0])
    assert (world.plant.d.qpos == before).all()


def test_the_dice_drop_one_of_balances_verified_drops_with_its_sideways_speed(world):
    from hw.drop import DROP, DROP_V

    rolled = [world.ball("drop", roll="verified") for _ in range(12)]
    assert all(r is not None and r["verified"] for r in rolled)  # every one inside the square the Monte Carlo verified
    speeds = [r["speed"] for r in rolled if r is not None]
    assert max(speeds) > 0.3 * DROP_V and max(speeds) <= DROP_V * np.sqrt(2) + 0.1  # sideways speed, not v = 0
    assert len(set(speeds)) == len(speeds) and DROP["v"] == pytest.approx(DROP_V * np.sqrt(2))
