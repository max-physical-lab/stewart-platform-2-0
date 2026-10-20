"""The rim layout study's pieces (design/extcam_layout.py, balance/extcam.py presets): no plant, no flights."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.extcam import EXT3, MODES, RIM_PRESETS, USB2_ISO, preset, rim, spec_of
from balance.extvis import PLATE_TOP
from design.extcam_layout import Layout, flags, tilt_coverage
from host.extfeed import ExtFeed
from host.flight import Flight, FlightSpec

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"


def test_usb_load_of_the_modes_and_the_buses_three_cameras_need():
    assert EXT3.usb_bytes == pytest.approx(0.15 * 1280 * 960 * 120)
    per_bus = {m: int(USB2_ISO // EXT3.mode(m).usb_bytes) for m in MODES}
    assert per_bus["1280x960@120"] == 1 and per_bus["640x480@240"] == 2 and per_bus["320x240@480"] == 4
    assert flags(Layout().rig(), Layout())["usb_buses"] == 3
    lay = Layout(mode="320x240@480")
    assert flags(lay.rig(), lay)["usb_buses"] == 1


def test_elevation_aims_the_optical_axis_up_from_the_horizon_toward_the_center():
    for e in (0.0, 45.0, 90.0, 120.0):
        rig = rim(EXT3, 3, 30.0, elev=e)
        for c in rig.cams:
            u = np.array([c.pos[0], c.pos[1], 0.0]) / np.hypot(*c.pos[:2])
            fwd = c.rot[2]
            assert fwd[2] == pytest.approx(math.sin(math.radians(e)), abs=1e-9)
            assert fwd @ -u == pytest.approx(math.cos(math.radians(e)), abs=1e-9)
            assert c.pos[2] == pytest.approx(PLATE_TOP + 10.0)
    per_cam = rim(EXT3, 3, 30.0, elev=(30.0, 60.0, 90.0))
    assert [c.rot[2][2] for c in per_cam.cams] == pytest.approx([0.5, math.sqrt(3) / 2, 1.0])


def test_a_layouts_label_names_everything_that_distinguishes_it():
    a, b = Layout(), Layout(radius=140.0)
    assert a.label() != b.label() and a != b
    assert Layout(elev=(45.0, 30.0, 45.0)).label() != a.label()


def test_the_mount_azimuth_flag_is_the_angle_to_the_nearest_leg_mount():
    assert flags(Layout(az0=30.0).rig(), Layout(az0=30.0))["post_deg"] == pytest.approx(45.0, abs=1e-6)  # the sectors' middle
    assert flags(Layout(az0=75.0).rig(), Layout(az0=75.0))["post_deg"] == pytest.approx(0.0, abs=1e-6)  # on a mount


def test_coverage_of_tilted_approaches_is_a_share_and_a_camera_looking_up_sees_the_middle():
    up = tilt_coverage(Layout(elev=(80.0,) * 3).rig())
    flat = tilt_coverage(Layout(elev=(5.0,) * 3).rig())
    assert all(0.0 <= v <= 1.0 for v in up.values()) and set(up) == {"tilt0", "tilt17", "tilt30", "tilt"}
    assert up["tilt"] > flat["tilt"]  # skimming the plate sees nothing above it


def test_the_chosen_presets_are_buildable_and_agree_with_the_study_layout():
    for name, kw in RIM_PRESETS.items():
        rig, lay = preset(name), Layout.of(name)
        assert len(rig.cams) == 3 and rig.mounted and rig.cams[0].spec == spec_of(name) == lay.spec()
        assert flags(rig, lay)["post_deg"] >= 15.0 - 1e-6  # the study's constraint
        assert flags(rig, lay)["glare"] == 0 or lay.lens.startswith("fish")  # (a fisheye sees its neighbours: they are occluders in `seen`)
        for c, d in zip(rig.cams, lay.rig().cams):
            assert c.pos == pytest.approx(d.pos) and c.rot == pytest.approx(d.rot)
        assert kw["mode"] in MODES
    assert flags(preset("ext3_best"), Layout.of("ext3_best"))["usb_buses"] == 1
    assert flags(preset("ext3_listed"), Layout.of("ext3_listed"))["usb_buses"] == 3  # only the module's listed mode


def test_a_ray_update_keeps_the_covariance_symmetric_and_positive_after_many_exact_rays():
    c = Camera(json.loads((ASSETS / "rig.json").read_text()))
    f = Flight(c, BALLS["golf"], lambda t: (c.center[2] + c.plate_top - 800.0, 0.0), FlightSpec())
    ANCHOR = np.array([0.0, 0.0, 191.6])
    p = np.array([10.0, -20.0, 700.0])
    cams = [ANCHOR + [800.0, 0, 300], ANCHOR + [-400.0, 700, 300], ANCHOR + [-400.0, -700, 300]]
    for k in range(300):
        o = cams[k % 3]
        d = (p - o) / np.linalg.norm(p - o)
        f.ray(1e-3 * k, o, d, 4e-4)
    P = f.P
    assert np.abs(P - P.T).max() <= 1e-9 * np.abs(P).max()
    assert np.linalg.eigvalsh((P + P.T) / 2).min() > 0


def test_plans_on_views_are_throttled_by_ext_every():
    class Mode(ExtFeed):
        n = 0
        flight = type("F", (), {"ray": lambda *a: None})()  # pyright: ignore[reportAssignmentType]

        def _ext_ready(self):
            return True

        def _ext_done(self, now):
            self.n += 1

    m = Mode()
    host = type("H", (), {"t": 0.0})()
    for k in range(100):  # a view every ms for 100 ms
        v = type("V", (), {"px": (1, 1), "mounted": False, "origin": np.zeros(3), "direction": np.array([0, 0, 1.0]), "t": 1e-3 * k,
                           "ready": 1e-3 * k, "sigma": 1e-3})()
        m.ext(v, host)
    assert 24 <= m.n <= 26  # 100 ms / EVERY (4 ms)
