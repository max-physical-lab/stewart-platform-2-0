"""Fisheye external cameras (balance/extfish.py) and the rim layouts built on explicit azimuths (no plant)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from balance import extfish
from balance.extcam import EXT3, ExtCam, preset, rim
from design.extcam_fish import mixed
from design.extcam_layout import Layout, flags, j_eq


def test_focal_length_puts_the_long_sides_edge_at_half_the_field():
    for deg in (160.0, 180.0, 200.0):
        f = extfish.focal(1280, deg)
        c = np.array([math.sin(math.radians(deg / 2)), 0.0, math.cos(math.radians(deg / 2))])
        assert extfish.project(c, f, 1280, 960)[0] == pytest.approx(1280, abs=1e-6)  # the edge, on the sensor's long side
    assert EXT3.lens("fish180").f == pytest.approx(1280 / 2 / (math.pi / 2))


def test_ray_inverts_project_across_the_field():
    f = extfish.focal(1280, 200.0)
    rng = np.random.default_rng(0)
    c = rng.normal(size=(200, 3))
    c = c[(extfish.angle(c) < math.radians(95)) & (np.abs(extfish.project(c, f, 1280, 960)[:, 0] - 640) < 600)]
    uv = extfish.project(c, f, 1280, 960)
    back = extfish.ray(uv, f, 1280, 960)
    assert back == pytest.approx(c / np.linalg.norm(c, axis=1, keepdims=True), abs=1e-9)
    assert extfish.ray(np.array([640.0, 480.0]), f, 1280, 960) == pytest.approx([0, 0, 1])


def test_a_fisheye_camera_sees_beside_and_behind_the_horizon_a_pinhole_cannot():
    pin = ExtCam.look([0, 0, 0], [0, 0, 1000], 0.0, EXT3)
    fish = ExtCam.look([0, 0, 0], [0, 0, 1000], 0.0, EXT3.lens("fish200"))
    side = np.array([[1000.0, 0.0, -100.0]])  # 96° from the axis: inside a 200° field (edge 100°), behind a pinhole's plane
    assert not pin.in_view(side, 21.35)[0] and fish.in_view(side, 21.35)[0]
    behind = np.array([[0.0, 0.0, -1000.0]])
    assert not fish.in_view(behind, 21.35)[0]
    # the ball's apparent diameter: 2 f asin(R/d), the same radial scale all over the image
    assert fish.diameter(np.array([[0, 0, 1000.0]]), 21.35)[0] == pytest.approx(2 * fish.spec.f * math.asin(0.02135), rel=1e-9)


def test_the_pinhole_default_is_unchanged_by_the_fisheye_branches():
    c = rim(EXT3).cams[0]
    P = np.array([[10.0, 20.0, 300.0]])
    uv, z = c.project(P)
    d = (P - c.pos)[0]
    assert c.ray(uv[0]) @ (d / np.linalg.norm(d)) == pytest.approx(1.0, abs=1e-12)
    assert c.project(c.pos + 500 * c.rot[2])[0] == pytest.approx([640, 480], abs=1e-9)
    assert preset("ext3").cams[0].spec.fisheye is None


def test_explicit_azimuths_place_any_number_of_cameras_and_default_spacing_is_unchanged():
    r4 = rim(EXT3, az=(0.0, 90.0, 180.0, 270.0), elev=(110.0, 45.0, 45.0, 45.0))
    assert r4.n == 4 and r4.cams[0].pos[:2] == pytest.approx([150.0, 0.0])
    assert r4.cams[0].rot[2][0] > 0 and r4.cams[1].rot[2][1] < 0  # the first leans outward (+x), camera 1 (at +y) looks in
    same = rim(EXT3, 3, 30.0, 150.0, 10.0, elev=45.0)
    explicit = rim(EXT3, az=tuple(30.0 + 120.0 * k for k in range(3)), elev=45.0)
    for a, b in zip(same.cams, explicit.cams):
        assert a.pos == pytest.approx(b.pos, abs=1e-9) and a.rot == pytest.approx(b.rot, abs=1e-9)


def test_the_mixed_family_has_an_outward_camera_toward_the_pitcher_and_a_four_camera_control():
    fam = mixed()
    assert all(len(lay.elev) == len(lay.az) for lay in fam if lay.az)
    out = [lay for lay in fam if lay.az and lay.elev[0] > 90]
    assert out and all(lay.rig().cams[0].rot[2][0] > 0 for lay in out if lay.az and lay.az[0] == 0.0)  # leaning toward +x at the pitcher's azimuth
    assert any(lay.az and len(lay.az) == 4 and set(lay.elev) == {45.0} for lay in fam)
    lay = out[0]
    assert flags(lay.rig(), lay)["usb_buses"] == 1


def test_j_eq_gives_catch_and_return_half_each():
    m = {"lead_list": [0.4] * 6 + [0.0] * 6 + [0.4] * 3, "near_list": [1.0] * 6 + [0.0] * 6 + [1.0] * 3, "touch_list": [0.0] * 6 + [200.0] * 6 + [0.0] * 3,
         "tilt": 0.5}
    eq = j_eq(m)
    assert eq == pytest.approx(0.40 * 0.5 + 0.15 * 0.5 + 0.15 * 0.5 + 0.15 * 0.5 + 0.15 * 0.5 * (1 + 1 / 21))
    assert Layout(az=(0.0, 120.0)).label() != Layout().label()
