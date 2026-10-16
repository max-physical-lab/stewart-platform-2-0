"""Integration: rig extraction on the committed STEP (~20 s, loads the CAD)."""

from pathlib import Path

import pytest

from twin.rig import BODIES, build_rig
from twin.step_parts import load_parts

STEP = Path(__file__).resolve().parent.parent / "cad" / "simplified.step"


@pytest.fixture(scope="module")
def parts():
    return load_parts(STEP)


@pytest.fixture(scope="module")
def rig(parts):
    return build_rig(parts)


def test_every_solid_in_exactly_one_body(parts, rig):
    ids = list(rig["frame"]) + list(rig["platform"]["ids"])
    for g in rig["legs"]:
        ids += [pid for b in BODIES if b != "mount" for pid in g["bodies"][b]]
    assert sorted(ids) == sorted(p.id for p in parts)
    assert set(rig["names"]) == {p.id for p in parts}


def test_six_identical_legs(rig):
    legs = rig["legs"]
    assert [g["index"] for g in legs] == list(range(6))
    for key in ("crank_len", "rod_len"):
        vals = [g[key] for g in legs]
        assert max(vals) - min(vals) < 0.01, (key, vals)


def test_joint_axes_meet_at_centers(rig):
    for g in rig["legs"]:
        assert g["check"]["lower_axes_rms_mm"] < 0.01
        assert g["check"]["upper_axes_rms_mm"] < 0.01
        assert abs(g["check"]["A_vs_Rc_deg"] - 90) < 0.1


def test_platform_center_is_symmetric(rig):
    x, y, _ = rig["platform"]["center"]
    assert abs(x) < 0.01 and abs(y) < 0.01
