"""plant/occlusion.py takes the plate's top and the leg mounts' axes from rig JSON, not from typed numbers.

The mounts are the bolt pattern the mating puts on the plate (rig JSON legs[i].plate_holes; the mount's bolted upper
joint agrees), 117.5 mm from the axis. The catalog's mount parts are the CAD placement before bolting, so they are not
the source (the earlier 163 mm ring came from there and the pivot radius, and was 45 mm out)."""

import json

import numpy as np
import pytest

from core import paths
from core.rig import rig_of, zero_placement_of
from plant import occlusion as O


def test_posts_are_the_bolted_mounts_axes():
    rig = rig_of()
    c = np.asarray(rig["platform"]["center"])[:2]
    assert len(O.posts()) == 6
    for p, g in zip(O.posts(), rig["legs"], strict=True):
        upper = np.asarray(g["mount"]["R"]) @ np.asarray(g["upper"]) + np.asarray(g["mount"]["t"])  # bolted upper joint
        np.testing.assert_allclose(np.asarray(p), upper[:2] - c, atol=1e-3)
        assert np.hypot(*p) == pytest.approx(117.5, abs=0.05)  # measured radius of the bolt centres, mm


def test_plate_top_is_the_built_plates_top_face():
    rig = rig_of()
    cat = json.loads((paths.ASSETS / "catalog.json").read_text())
    cad_top = max(p["bbox"][1][2] for p in cat["parts"] if p["name"] == "platform/moving_plate")  # CAD export frame
    home_shift = zero_placement_of(rig)["t"][2]  # the plate at home sits this far below the CAD export
    assert O.plate_top() == pytest.approx(cad_top + home_shift - rig["platform"]["center"][2], abs=0.01)
    assert O.plate_top() == pytest.approx(43.0, abs=0.01)  # measured, mm above the platform center


def test_mounts_and_lid_follow_the_plate():
    assert O.post_z() == pytest.approx((O.plate_top() - 16.0, O.plate_top() + 17.0))
    assert O.MACHINE.top == pytest.approx(O.plate_top() + O.POST_ABOVE)  # the lid stands above the mounts' tops
    assert all(np.hypot(*p) < O.plate_radius() for p in O.posts())  # the mounts are bolted to the disc
