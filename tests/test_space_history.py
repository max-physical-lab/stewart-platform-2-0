"""A verdict of the machine's motion space is a function of the pose (or the
chord) and the error alone: the probe's memory (distances, axes, culprit),
shared by every space on a collider, makes it faster, never changes the
answer. The same chord walked fresh and after neighbouring walks ends at
the same pose with the same stop (the JS's did not: golf's balance cap at
211° read 11.94° fresh, 12.17° after a walk toward 212°)."""

import json

import numpy as np
import pytest

from space.collide import Collider
from space.error import ERR
from space.limits import Limits
from space.scene import ASSETS, load_scene
from space.space import Space

HOME = [0, 0, 30, 0, 0, 0]
# each stops on a mesh pair under the error (108.6 mm crank, 12-01: the 68.8 mm one's roll -25° and roll+pitch 15° chords now
# reach their ends, so a roll+pitch -30° and a yaw 70° stand in; tested: pitch ±40° reaches, roll -45° stops on an R1 limit)
CHORDS = [[0, 0, 30, -30, -30, 0], [0, 0, 30, 0, 0, 70], [-130, 0, 30, 0, 0, 0], [0, 120, 30, 0, 0, 0]]


def _space(collider):
    scene = load_scene()
    limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
    return Space(scene.rig, collider, limits, err=ERR)


def _walk(sp, to):
    P = sp.platform()
    sp.segment(P, HOME)
    return sp.segment(P, to)


@pytest.fixture(scope="module")
def fresh():
    return [_walk(_space(Collider(load_scene())), c) for c in CHORDS]  # one new collider per chord (its walk to HOME first)


def test_a_chord_after_its_neighbours_ends_as_it_does_fresh(fresh):
    sp = _space(Collider(load_scene()))  # one collider, its memory shared by every walk on it
    rng = np.random.default_rng(3)
    for c, f in zip(CHORDS, fresh, strict=True):
        for _ in range(3):  # neighbouring chords first: they fill the memory near this one's end
            _walk(sp, np.asarray(c, float) + rng.normal(0, 1.0, 6) * [1, 1, 1, 0.5, 0.5, 0.5])
        w = _walk(sp, c)
        assert w["stop"] == f["stop"]
        assert w["u"] == f["u"] and np.array_equal(w["pose"], f["pose"])


def test_the_chords_stop_on_mesh_pairs(fresh):  # where the memory is used: else the test shows nothing
    assert all(f["stop"] and f["stop"]["type"] in ("clearance", "collision") and 0 < f["u"] < 1 for f in fresh)
