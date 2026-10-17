"""Integration: catalog + rig on the committed STEPs (~25 s, loads the CAD)."""

import numpy as np
import pytest

from twin.catalog import build_catalog
from twin.rig import BODIES, build_rig
from twin.model import load_model


@pytest.fixture(scope="module")
def parts():
    return load_model()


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
    assert len(set(names)) == len(parts) == 212 + 6  # main + camera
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


def test_camera_static_under_the_cover(parts, catalog, rig):
    """The camera sits on the frame inside the center ring, right below the
    small transparent cover, its board level."""
    by_name = {catalog["parts"][p.id]["name"]: p for p in parts}
    cam = [p for n, p in by_name.items() if n.startswith("frame/camera/")]
    assert sorted(n.split("/")[-1] for n in by_name if n.startswith("frame/camera/")) == \
        ["board", "header_2pin", "header_5pin", "screw_0", "screw_1", "set_screw"]
    assert {p.id for p in cam} <= set(rig["frame"])
    cover = by_name["frame/cover"].solid.bounding_box()
    ring = by_name["frame/center_ring"].solid.bounding_box()
    for p in cam:
        b = p.solid.bounding_box()
        assert b.max.Z < cover.min.Z  # below the cover, not touching it
        assert b.min.Z > ring.min.Z - 10
        assert max(abs(b.min.X), abs(b.max.X), abs(b.min.Y), abs(b.max.Y)) < ring.max.X


def test_camera_optics_through_acrylic(rig):
    """Pinhole on the lens axis looking straight up; 102 deg diagonal on a
    4:3 sensor; the acrylic slabs shrink the field on the plate top."""
    cam = rig["camera"]
    np.testing.assert_allclose(cam["dir"], [0, 0, 1], atol=1e-9)
    np.testing.assert_allclose(cam["position"][:2], [0, 0], atol=1e-6)
    th, tv = (np.tan(np.radians(cam[k]) / 2) for k in ("fov_h_deg", "fov_v_deg"))
    assert abs(np.hypot(th, tv) - np.tan(np.radians(51))) < 1e-9
    assert abs(th / tv - 4 / 3) < 1e-9
    f = cam["home_plate_top"]
    for k in ("h", "v", "diag"):
        assert 0 < f["pinhole"][k] - f["refracted"][k] < 6
    assert f["refracted"]["h"] > 110 > f["refracted"]["v"]  # plate r=110 overflows in v


def test_flat_slab_optics():
    from twin.camera import reach, slab_shift
    assert reach(0.0, 0, [(10, 16)], 30) == 0
    assert abs(reach(np.radians(45), 0, [], 30) - 30) < 1e-12
    assert reach(np.radians(45), 0, [(10, 16)], 30) < 30  # refraction bends inward
    assert slab_shift(0.0, 6) == 0 and 0.3 < slab_shift(np.radians(10), 6) < 0.4
