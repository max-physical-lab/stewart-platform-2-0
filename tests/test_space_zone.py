"""The bearing zones sit on the bearings (space/kin.py bearing): A's on its
pivot, the hub, not on its axis's foot nearest the machine's origin (rig
point, ~163 mm off); the other joints' on their points."""

import json

import numpy as np

from space.collide import Collider
from space.kin import Legs, bearing
from space.scene import load_scene

RIG = json.loads(open("web/assets/rig.json").read())


def test_a_bearing_is_the_ik_pivot_and_the_others_their_points():
    L = Legs(RIG)
    for n, g in enumerate(RIG["legs"]):
        assert np.allclose(bearing(g, 0), L.pivot[n], atol=1e-12)
        assert np.linalg.norm(bearing(g, 0) - np.asarray(g["joints"][0]["point"])) > 100  # the foot is far off
        for j in range(1, len(g["joints"])):
            assert np.array_equal(bearing(g, j), np.asarray(g["joints"][j]["point"], float))


def test_the_collider_zones_are_centered_on_the_bearings():
    C = Collider(load_scene())
    for n, g in enumerate(RIG["legs"]):
        for j in range(len(g["joints"])):
            assert np.array_equal(C.joints[n][j][0], bearing(g, j))
