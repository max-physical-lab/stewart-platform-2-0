"""External cameras: geometry, triangulation, visibility, the tracker's clock, latency and motion (no plant)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from balance.extcam import (EXT3, EXT3_FAST, EXT3_IDEAL, LENSES, MODES, ExtCam, fov_diag, preset, ring, rim,
                            triangulate)
from balance.extvis import PLATE_TOP, POSTS, Machine, blocked_by_machine, blocked_by_sphere, blocked_on_plate
from balance.exttrack import rotate

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
ANCHOR = np.array([0.0, 0.0, 191.6])
BALL_R = 21.35
G = 9810.0


def tilt(a_deg: float, axis=0) -> np.ndarray:
    a = math.radians(a_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]]) if axis == 0 else np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def test_the_default_optics_are_the_rigs():
    rig = json.loads((ASSETS / "rig.json").read_text())
    cam = rig["camera"]
    assert EXT3.f == pytest.approx(648.3, abs=0.6)  # rig.json: 480 / tan(36.54°)
    assert fov_diag(LENSES["2.4mm/102°"]) == pytest.approx(cam["fov_deg"], abs=0.3)
    top = cam["acrylic"]["slabs_home_z"][1][1] - rig["platform"]["center"][2]
    assert PLATE_TOP == pytest.approx(top, abs=0.01) and rig["platform"]["radius"] == 140.0  # the plate frame's constants
    c = ring(ANCHOR).cams[0]
    uv, z = c.project(c.pos + 2000 * c.rot[2])
    assert uv == pytest.approx([640, 480], abs=1e-6) and z == pytest.approx(2000)
    assert c.ray(uv) == pytest.approx(c.rot[2])
    assert MODES["1280x960@120"][:3] == (1280, 960, 120.0)
    assert preset("ext3_fast").cams[0].spec.fps == 240 and EXT3_IDEAL.latency == 0.001 and EXT3_FAST.noise_px == 0.3


def test_the_default_layout_is_three_cameras_on_the_rim_in_the_free_sectors():
    r = preset("ext3")
    assert r.mounted and r.n == 3
    pos = np.array([c.pos for c in r.cams])
    assert np.hypot(pos[:, 0], pos[:, 1]) == pytest.approx(150.0) and pos[:, 2] == pytest.approx(PLATE_TOP + 10.0)
    az = np.sort(np.degrees(np.arctan2(pos[:, 1], pos[:, 0])) % 360)
    assert az == pytest.approx([30, 150, 270])  # the sectors between the leg-mount pairs (75°/105°, 195°/225°, 315°/345°)
    post_az = sorted(math.degrees(math.atan2(y, x)) % 360 for x, y in POSTS)
    assert post_az == pytest.approx([75, 105, 195, 225, 315, 345])
    for c in r.cams:  # aimed 300 mm above the top face over the center
        uv, _ = c.project(np.array([0.0, 0, PLATE_TOP + 300.0]))
        assert uv == pytest.approx([640, 480], abs=1e-6)
    up = rim(aim_radius=150.0).cams[0]  # straight up
    assert up.rot[2] == pytest.approx([0, 0, 1], abs=1e-9)
    assert np.linalg.det(up.rot) == pytest.approx(1)


def test_a_camera_on_the_plate_is_where_the_plate_is():
    r = preset("ext3")
    R, x = tilt(12.0) @ tilt(8.0, 1), np.array([5.0, -3.0, 160.0])
    for cm, wc in zip(r.cams, r.at(R, x)):
        assert wc.pos == pytest.approx(x + R @ cm.pos)
        assert wc.rot @ wc.rot.T == pytest.approx(np.eye(3))
        P = np.array([10.0, 20.0, 400.0])
        assert wc.project(P)[0] == pytest.approx(cm.project((P - x) @ R)[0])  # (the same pixel, in either frame)
    f = ring(ANCHOR)
    assert f.at(R, x)[0] is f.cams[0]  # a fixed camera does not move


@pytest.mark.parametrize("name", ["ext3", "ext3_fast", "ext3_ideal"])
def test_triangulation_is_unbiased_and_its_covariance_is_the_scatter(name):
    rig = preset(name)
    spec = rig.cams[0].spec
    R, x = tilt(9.0), np.array([0.0, 0.0, 120.0])  # a tilted, raised plate
    cams = rig.at(R, x)
    P = x + R @ np.array([30.0, -20.0, 260.0])
    rng = np.random.default_rng(1)
    uv0 = np.array([c.project(P)[0] for c in cams])
    est = []
    for _ in range(3000):
        X, cov = triangulate(cams, uv0 + rng.normal(0, spec.noise_px, uv0.shape), spec.noise_px)
        est.append(X)
    est = np.array(est)
    sd = est.std(0)
    assert np.abs(est.mean(0) - P).max() < 4 * sd.max() / np.sqrt(len(est))  # unbiased (to 4 standard errors)
    assert np.sqrt(np.diag(cov)) == pytest.approx(sd, rel=0.06)
    scale = np.sqrt(np.outer(np.diag(cov), np.diag(cov)))  # (a covariance entry's sampling error: ≤ 2.6 % of this)
    assert np.all(np.abs(np.cov(est.T) - cov) < 0.1 * scale)


def test_two_views_are_enough_and_more_help():
    rig = preset("ext3")
    P = np.array([0.0, 0.0, 300.0])
    uv = np.array([c.project(P)[0] for c in rig.cams])
    X2, C2 = triangulate(rig.cams[:2], uv[:2], 0.4)
    X3, C3 = triangulate(rig.cams, uv, 0.4)
    assert X2 == pytest.approx(P, abs=1e-6) and X3 == pytest.approx(P, abs=1e-6)  # noiseless: exact
    assert np.trace(C3) < np.trace(C2)


def test_visibility_follows_the_field_of_view_and_the_apparent_size():
    cam = ring(ANCHOR).cams[0]
    assert cam.in_view(cam.pos + 800 * cam.rot[2], BALL_R)
    assert not cam.in_view(cam.pos - 800 * cam.rot[2], BALL_R)  # behind it
    assert not cam.in_view(cam.pos + 800 * cam.rot[2] + 900 * cam.rot[0], BALL_R)  # off to the side
    assert not cam.in_view(cam.pos + 20000 * cam.rot[2], BALL_R) and cam.in_view(cam.pos + 3000 * cam.rot[2], BALL_R)  # 1.4 px at 20 m
    assert cam.diameter(cam.pos + 1000 * cam.rot[2], BALL_R) == pytest.approx(2 * 648.3 * BALL_R / 1000, rel=2e-3)


def test_rim_cameras_see_the_column_over_the_plate_and_the_plate_and_its_mounts_hide_what_they_should():
    r = preset("ext3")
    col = np.array([[0.0, 0.0, PLATE_TOP + z] for z in (25, 60, 100, 200, 400, 600)])
    seen = r.seen(col, BALL_R)
    assert seen[:, 2:].all()  # all three see the column over the center from 100 mm up to 600 mm
    assert not seen[:, :2].any()  # the default aim (300 mm up over the center) leaves the last 60 mm above the plate blind
    assert not r.seen(np.array([0.0, 0, PLATE_TOP - 80.0]), BALL_R).any()  # under the plate: out of view / behind it
    assert blocked_on_plate(np.array([0.0, 0, PLATE_TOP - 20.0]), np.array([0.0, 0, PLATE_TOP + 50.0]))  # through the disc
    assert not blocked_on_plate(np.array([150.0, 0, PLATE_TOP + 10.0]), np.array([0.0, 0, PLATE_TOP + 25.0]))
    x, y = POSTS[0]  # a ray along the rim through a leg mount's height
    assert blocked_on_plate(np.array([x * 2.6, y * 2.6, PLATE_TOP + 5.0]), np.array([x * 0.2, y * 0.2, PLATE_TOP + 5.0]))
    assert not blocked_on_plate(np.array([x * 2.6, y * 2.6, PLATE_TOP + 40.0]), np.array([x * 0.2, y * 0.2, PLATE_TOP + 40.0]))


def test_the_plates_tilt_moves_the_rim_cameras_views_with_it():
    r = preset("ext3")
    P = np.array([0.0, 0.0, PLATE_TOP + 200.0])
    assert r.seen(P, BALL_R).all()
    for a in (17, 30):
        R = tilt(a)
        assert r.seen(R @ P, BALL_R, R, np.zeros(3)).all()  # the same place in the plate frame: the same views


def test_the_machine_hides_a_ball_from_a_fixed_camera_below_its_lid_and_a_ball_on_the_plate_is_seen():
    R, x = np.eye(3), np.zeros(3)
    ball = np.array([0.0, 0.0, 43.0 + BALL_R])  # resting on the plate top (43 mm above its origin)
    assert not blocked_by_machine([700.0, 0, 500.0], ball, R, x)
    assert blocked_by_machine([700.0, 0, -40.0], ball, R, x)  # a camera under the lid: through the machine
    assert not blocked_by_machine([700.0, 0, 300.0], ball, R, x)
    t = tilt(15.0, 1)
    assert not blocked_by_machine([700.0, 0, 120.0], t @ [0, 0, 43.0 + BALL_R], t, x)  # on a tilted plate: the lid tilts with it
    assert not blocked_by_machine([-700.0, 0, 120.0], ball + [-100, 0, 0], R, x)  # outside the region: clear
    assert Machine().radius == 190.0


def test_a_camera_in_the_way_hides_the_ball():
    a, b = np.array([700.0, 0, 500]), np.array([-700.0, 0, 500])
    mid = np.array([0.0, 0, 520])
    assert blocked_by_sphere(a, b, mid, 30) and not blocked_by_sphere(a, b, mid + [0, 0, 100], 30)
    assert not blocked_by_sphere(mid, b, mid, 30)  # from inside itself: not blocked by itself


def test_rotate_turns_a_frame_by_the_angular_velocity():
    R = rotate(np.array([0.0, 0.0, 2.0]), np.eye(3), 0.25)  # 0.5 rad about z
    assert R @ [1, 0, 0] == pytest.approx([math.cos(0.5), math.sin(0.5), 0])
    assert rotate(np.array([0.0, 0, 2.0]), np.eye(3), -0.25) @ [1, 0, 0] == pytest.approx([math.cos(0.5), -math.sin(0.5), 0])


def test_look_is_orthonormal_and_roll_turns_the_image():
    c = ExtCam.look([700, 0, 500], [0, 0, 500], 0.0)
    assert c.rot @ c.rot.T == pytest.approx(np.eye(3)) and np.linalg.det(c.rot) == pytest.approx(1)
    c90 = ExtCam.look([700, 0, 500], [0, 0, 500], 90.0)
    assert c90.rot[0] == pytest.approx(c.rot[1]) and c90.rot[1] == pytest.approx(-c.rot[0])  # a quarter turn
    up = c.project(np.array([0, 0, 800.0]))[0]
    assert up[1] < 480 and up[0] == pytest.approx(640)  # above the aim: higher in the image (smaller v)

