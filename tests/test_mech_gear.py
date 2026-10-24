"""mech/gear.py: the ratio what-if (SP2_GEAR) — as built it is rig.json's own dict; other pulleys move N, the belt
and the intermediate inertia; what rig.json cannot model is refused."""

from __future__ import annotations

import pytest

from mech import gear
from twin.belt import open_belt

GB = {"ratio": 16.0, "stages": [
    {"z_drive": 20, "z_driven": 80, "ratio": 4.0, "pitch_mm": 2.0, "center_mm": 60.0, "belt_mm3": 1134.6,
     **open_belt(20, 80, 2.0, 60.0)} for _ in range(2)],
    "groups": {"motor": {"I_axis_mm5": 1.0}, "intermediate": {"I_axis_mm5": 1000.0}, "output": {"I_axis_mm5": 9.0}}}
RIG = {"gearbox": GB}


def test_as_built_is_the_same_dict(monkeypatch):
    monkeypatch.delenv(gear.ENV, raising=False)
    assert gear.spec(RIG) is GB and gear.ratio(RIG) == 16.0
    monkeypatch.setenv(gear.ENV, "20:80,20:80")
    assert gear.spec(RIG) is GB  # the built teeth: bit-for-bit main


def test_candidate(monkeypatch):
    monkeypatch.setenv(gear.ENV, gear.CANDIDATES[10])
    g = gear.spec(RIG)
    s1 = g["stages"][0]
    assert g["ratio"] == 10.0 and s1["z_driven"] == 50 and g["stages"][1] == GB["stages"][1]
    assert s1["belt_len_mm"] == pytest.approx(191.52, abs=0.01)  # 2C·cosφ + π(r1 + r2) + 2φ(r2 − r1)
    assert s1["belt_mm3"] == pytest.approx(1134.6 * s1["belt_len_mm"] / GB["stages"][0]["belt_len_mm"])
    assert g["groups"]["intermediate"]["I_axis_mm5"] == pytest.approx(1000.0 * (50 / 80) ** 4)
    assert s1["wrap_deg"] > GB["stages"][0]["wrap_deg"]  # a smaller driven pulley wraps the motor pulley more
    assert gear.ratio(RIG) == 10.0


@pytest.mark.parametrize("bad", ["16:80,20:80", "20:80,20:60", "20:80", "x", "20:5,20:80"])
def test_refused(monkeypatch, bad):
    monkeypatch.setenv(gear.ENV, bad)
    with pytest.raises(ValueError):
        gear.spec(RIG)
