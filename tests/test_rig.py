"""Integration: catalog + rig on the committed STEP (~25 s, loads the CAD)."""

from pathlib import Path

import numpy as np
import pytest

from twin.catalog import build_catalog
from twin.rig import BODIES, build_rig
from twin.step_parts import load_parts

STEP = Path(__file__).resolve().parent.parent / "cad" / "simplified.step"


@pytest.fixture(scope="module")
def parts():
    return load_parts(STEP)


@pytest.fixture(scope="module")
def catalog(parts):
    return build_catalog(parts)


@pytest.fixture(scope="module")
def rig(parts, catalog):
    return build_rig(parts, catalog)


def test_every_solid_has_a_cad_color(parts):
    assert all(p.color is not None for p in parts)


def test_catalog_names_unique_and_organized(parts, catalog):
    names = [catalog["parts"][p.id]["name"] for p in parts]
    assert len(set(names)) == len(parts) == 212
    assert {n.split("/")[0] for n in names} == {"frame", "legs", "platform"}
    for i in range(6):  # every leg has the same inventory
        leg = sorted(n.split("/", 2)[2] for n in names if n.startswith(f"legs/leg_{i}/"))
        assert leg == sorted(n.split("/", 2)[2] for n in names if n.startswith("legs/leg_0/"))
    assert all(e["finish"] in catalog["finishes"] for e in catalog["parts"].values())


def test_every_solid_in_exactly_one_body(parts, rig):
    ids = list(rig["frame"]) + list(rig["platform"]["ids"])
    for g in rig["legs"]:
        ids += [pid for b in BODIES for pid in g["bodies"][b]]
    assert sorted(ids) == sorted(p.id for p in parts)


def test_six_identical_legs(rig):
    for key in ("crank_len", "rod_len"):
        vals = [g[key] for g in rig["legs"]]
        assert max(vals) - min(vals) < 1e-3, (key, vals)


def test_joint_axes_meet_and_point_consistently(rig):
    for g in rig["legs"]:
        assert g["check"]["lower_axes_rms_mm"] < 1e-3
        assert g["check"]["upper_axes_rms_mm"] < 1e-3
        assert abs(g["check"]["A_vs_Rc_deg"] - 90) < 0.1
        a = g["joints"][0]["dir"]
        radial = g["pivot"] * np.array([1, 1, 0])
        assert a @ radial > 0, "motor axis A must point outward (gearbox -> hub)"


def test_platform_center_is_symmetric(rig):
    x, y, _ = rig["platform"]["center"]
    assert abs(x) < 1e-3 and abs(y) < 1e-3


def test_mounts_bolted_to_plate(rig):
    """Each mount's 3-hole pattern sits exactly on its own plate triangle,
    its bearing axis R3 becomes vertical, and all legs agree on home."""
    for g in rig["legs"]:
        assert g["check"]["hole_fit_mm"] < 1e-3
        r3 = g["mount"]["R"] @ g["joints"][5]["dir"]
        assert abs(abs(r3[2]) - 1) < 1e-9
        assert g["check"]["home_Rr_vs_R3_deg"] > 30  # far from gimbal lock
    uppers = [g["mount"]["R"] @ g["upper"] + g["mount"]["t"] for g in rig["legs"]]
    assert len({tuple(np.round(u, 3)) for u in uppers}) == 6
    assert np.ptp([u[2] for u in uppers]) < 1e-6


GEARBOX = STEP.parent / "full_gearbox.step"


@pytest.fixture(scope="module")
def geared(parts, catalog):
    import copy

    from twin import gearbox
    from twin.drive import install

    gparts, spec = gearbox.load(GEARBOX)
    cat = copy.deepcopy(catalog)
    out = install(parts, cat, gparts, spec)
    return spec, out, cat, build_rig(out, cat)


def test_gearbox_measured_ratio(geared):
    """Two GT2 stages 20T -> 80T at 60 mm: 1:16, as designed."""
    spec = geared[0]
    assert spec["ratio"] == pytest.approx(16.0)
    for s in spec["stages"]:
        assert (s["z_drive"], s["z_driven"]) == (20, 80)
        assert s["pitch_mm"] == pytest.approx(2.0, abs=1e-3)
        assert s["center_mm"] == pytest.approx(60.0, abs=0.05)


def test_gearbox_installed_on_every_leg(geared):
    _, out, cat, rig = geared
    names = {cat["parts"][p.id]["name"] for p in out}
    for i, g in enumerate(rig["legs"]):
        root = f"legs/leg_{i}/drive"
        assert f"{root}/gearbox" not in names and f"{root}/gearbox/output" in names
        assert g["drive"]["mirrored"] == (i % 2 == 1)  # odd motor blocks are mirror images
        assert [x["gain"] for x in g["drive"]["groups"]] == [16, 4]
        out_ids = set(cat["legs"][i]["output_ids"])
        assert out_ids and out_ids <= set(g["bodies"]["crank"])
        s = [x["s"] for x in g["drive"]["supports"]]
        assert s == pytest.approx([x["s"] for x in rig["legs"][0]["drive"]["supports"]], abs=1e-6)
        for p in out:  # only the output (pulley + inserts) takes part in collisions
            e = cat["parts"][p.id]
            if e["name"].startswith(f"{root}/gearbox/"):
                assert e.get("collide", True) == (p.id in out_ids), e["name"]
