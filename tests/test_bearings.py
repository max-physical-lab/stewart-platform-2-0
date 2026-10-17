"""608ZZ bearings in the built twin (twin/bearings.py): count, place, owner, mass."""

import re
from collections import Counter

import numpy as np
import pytest

from twin.bearings import JOINTS

NAME = re.compile(r"legs/leg_(\d)/(\w+)/bearing_(\w+)_(\d)_(outer|inner|cage)")


@pytest.fixture(scope="module")
def bearings(catalog_json) -> list[tuple]:
    out = []
    for e in catalog_json["parts"]:
        if e["finish"] == "bearing":
            m = NAME.fullmatch(e["name"])
            assert m, e["name"]
            out.append((int(m[1]), m[2], m[3], int(m[4]), m[5], e))
    return out


def test_ten_bearings_per_leg(bearings, rig_json):
    per = Counter((leg, j, k) for leg, _, j, k, _, _ in bearings)
    assert len(per) == 10 * len(rig_json["legs"])
    assert set(per.values()) == {3}  # outer, inner, cage each
    assert Counter(j for _, j, _ in per) == {j: 2 * len(rig_json["legs"]) for j in JOINTS}


def test_rings_ride_the_bodies_across_the_joint(bearings):
    for _, body, j, _, role, e in bearings:
        housing, _, child = JOINTS[j]
        assert body == (child if role == "inner" else housing), e["name"]
        assert e["collide"] is False  # enclosed by the housing bore


def test_bearings_sit_on_their_joint_axis(bearings, rig_json):
    # rig joints are in CAD coordinates of the parts that define them
    for leg, _, j, _, _, e in bearings:
        jt = next(x for x in rig_json["legs"][leg]["joints"] if x["name"] == j)
        p, d = np.array(jt["point"]), np.array(jt["dir"]) / np.linalg.norm(jt["dir"])
        c = np.array(e["centroid"]) - p
        assert np.linalg.norm(c - (c @ d) * d) < 0.1, e["name"]


def test_bearings_sit_at_the_same_place_along_the_axis_on_every_leg(bearings, rig_json):
    # a seat mirrored along its axis still lies on it: the signed offset from
    # the joint center (rig joint dirs are oriented alike on every leg) catches it
    offsets: dict[tuple, list[float]] = {}
    for leg, _, j, k, role, e in bearings:
        if role != "outer":
            continue
        jt = next(x for x in rig_json["legs"][leg]["joints"] if x["name"] == j)
        d = np.array(jt["dir"]) / np.linalg.norm(jt["dir"])
        offsets.setdefault((j, k), []).append(float((np.array(e["centroid"]) - jt["point"]) @ d))
    for key, v in offsets.items():
        assert len(v) == len(rig_json["legs"]) and np.ptp(v) < 0.05, (key, v)
    for j in JOINTS:  # the pair straddles nothing twice: two distinct seats
        assert abs(offsets[(j, 1)][0] - offsets[(j, 2)][0]) > 6.9, j
