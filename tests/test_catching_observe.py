"""Camera observability, drops from any height and the capability map (catching/observe.py, drop.py, capability.py)."""

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.kin import pose_rotation
from catching.capability import vz_max
from catching.observe import Onboard, Stereo, crb, throws

GOLF = BALLS["golf"]


@pytest.fixture(scope="module")
def onboard(rig_json):
    return Onboard.from_rig(rig_json)


def test_pinhole_agrees_with_the_refracting_camera(rig_json, onboard):
    cam, R = Camera(rig_json), pose_rotation(0, 0, 0)
    for P in ([0, 0, 400.0], [80, 40, 300.0], [150, -100, 600.0], [300, 0, 1200.0]):
        P = np.array(P)
        # the acrylic only shifts rays sideways (~1 mm): a calibratable bias of ≤ 3 px here
        assert np.abs(cam.project(P, R) - onboard.measure(P * 1e-3, GOLF.radius)[:2]).max() < 3.0


def test_what_the_onboard_camera_sees(onboard):
    above = np.array([[0.0, 0.0, onboard.top + 0.5]])
    beside = np.array([[1.0, 0.0, onboard.top + 0.1]])
    assert onboard.sees(above, GOLF.radius)[0] and not onboard.sees(beside, GOLF.radius)[0]
    d = onboard.measure(above, GOLF.radius)[0, 2]
    assert d == pytest.approx(onboard.f * 2 * GOLF.radius / (above[0, 2] - onboard.eye[2]))


def test_a_lob_is_seen_and_a_flat_throw_is_not(onboard):
    th = throws([1.0, 2.0], [70.0, 30.0], 0.3, onboard.top, GOLF)
    r = crb(th, onboard, GOLF, onboard.top, 0.085)
    assert r["frames_used"][0] > 20 and r["sd_t_ms"][0] < 5 and r["sd_xy_mm"][0] < 15
    assert r["frames_used"][1] == 0 and np.isinf(r["sd_t_ms"][1])
    s = crb(th, Stereo(), GOLF, onboard.top, 0.085)  # a side stereo pair sees the whole flat throw
    assert s["frames_used"][1] > 30 and s["sd_t_ms"][1] < 1 and s["sd_xy_mm"][1] < 5


def test_the_bound_scales_with_the_pixel_noise(rig_json, onboard):
    th = throws([1.0], [70.0], 0.3, onboard.top, GOLF)
    fine = Onboard.from_rig(rig_json, sigma_px=onboard.sigma_px / 2, sigma_d=onboard.sigma_d / 2)
    a, b = crb(th, onboard, GOLF, onboard.top, 0.085), crb(th, fine, GOLF, onboard.top, 0.085)
    assert b["sd_xy_mm"][0] / a["sd_xy_mm"][0] == pytest.approx(0.5, abs=0.05)  # the drag prior barely matters


def test_vz_max_stops_at_the_first_failure():
    rows = [{"ball": "golf", "mode": "catch", "v_imp": v, "docked": True, "hop_mm": hop}
            for v, hop in ((1000, 0.5), (2000, 1.0), (3000, 5.0), (4000, 0.5))]
    rows.append({"ball": "golf", "mode": "still", "v_imp": 5000, "docked": False, "hop_mm": 0.0})
    assert vz_max(rows, "golf") == 2.0
    ok = {"ball": "golf", "mode": "catch", "docked": True, "hop_mm": 1.0}
    for bad in ({"land_v_rel": 400.0}, {"tripped": True}, {"error": "x"}, {"hop_mm": None},
                {"holds": 1, "touch_v_rel": []}, {"holds": 1, "touch_v_rel": [1000.0]}):  # a hold: 9 m/s onto
        # the still plate (> 877 N), whatever touches came after
        assert vz_max([{**ok, "v_imp": 1000}, {**ok, "v_imp": 9000, **bad}], "golf") == 1.0, bad
    assert vz_max([{**ok, "v_imp": 9000, "touch_v_rel": [1000.0]}], "golf") == 9.0


def test_drops_from_any_height():
    from catching.drop import allowed_force, dock_ceiling, impact_speed, peak_force, plate_stress, terminal
    from catching.flight import G
    pp = BALLS["pingpong"]
    assert 8.0 < terminal(pp) < 9.5 and terminal(GOLF) > 3 * terminal(pp)
    v = impact_speed([0.04, 100.0], pp)
    assert v[0] == pytest.approx(np.sqrt(2 * G * 0.04), rel=0.01)  # drag is nothing at 40 mm
    assert terminal(pp) * 0.99 < v[1] < terminal(pp)
    assert dock_ceiling(0.8, 30.0) == pytest.approx(0.8 ** 2 / (2 * G) - 0.75 * 0.8 ** 2 / 30, rel=1e-9)
    assert dock_ceiling(0.8, 30.0, c=0.5) > dock_ceiling(0.8, 30.0)  # bang-bang: the upper bound
    assert peak_force(GOLF, 2.0) / peak_force(GOLF, 1.0) == pytest.approx(2 ** 1.2)  # Hertz: τ ∝ v^−1/5
    assert plate_stress(allowed_force()) == pytest.approx(70e6)
