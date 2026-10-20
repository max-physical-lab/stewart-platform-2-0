"""External cameras: geometry, triangulation, visibility, the tracker's clock and latency (no plant)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from balance.extcam import EXT3, EXT3_FAST, EXT3_IDEAL, LENSES, MODES, ExtCam, fov_diag, preset, ring, triangulate
from balance.extvis import Machine, blocked_by_machine, blocked_by_sphere
from balance.exttrack import ExtTracker

ANCHOR = np.array([0.0, 0.0, 191.6])
BALL_R = 21.35


def test_the_default_optics_are_the_rigs():
    rig = json.loads((Path(__file__).resolve().parent.parent / "web" / "assets" / "rig.json").read_text())["camera"]
    assert EXT3.f == pytest.approx(648.3, abs=0.6)  # rig.json: 480 / tan(36.54°)
    assert fov_diag(LENSES["2.4mm/102°"]) == pytest.approx(rig["fov_deg"], abs=0.3)
    cam = ring(ANCHOR).cams[0]
    top = cam.pos + 2000 * cam.rot[2]
    uv, z = cam.project(top)
    assert uv == pytest.approx([640, 480], abs=1e-6) and z == pytest.approx(2000)
    assert cam.ray(uv) == pytest.approx(cam.rot[2])


def test_the_default_layout_is_the_specified_ring():
    r = ring(ANCHOR)
    pos = np.array([c.pos - ANCHOR for c in r.cams])
    assert np.hypot(pos[:, 0], pos[:, 1]) == pytest.approx(700) and pos[:, 2] == pytest.approx(500)
    az = np.degrees(np.arctan2(pos[:, 1], pos[:, 0])) % 360
    assert np.sort(np.diff(np.sort(az))) == pytest.approx([120, 120])
    for c in r.cams:  # aimed at the point 0.5 m above the center
        uv, _ = c.project(ANCHOR + [0, 0, 500])
        assert uv == pytest.approx([640, 480], abs=1e-6)
    assert preset("ext3_fast", ANCHOR).cams[0].spec.fps == 240 and EXT3_IDEAL.latency == 0.001 and EXT3_FAST.noise_px == 0.3
    assert MODES["1280x960@120"][:3] == (1280, 960, 120.0)


@pytest.mark.parametrize("name", ["ext3", "ext3_fast", "ext3_ideal"])
def test_triangulation_is_unbiased_and_its_covariance_is_the_scatter(name):
    rig = preset(name, ANCHOR)
    spec = rig.cams[0].spec
    P = ANCHOR + [60.0, -40.0, 450.0]
    rng = np.random.default_rng(1)
    uv0 = np.array([c.project(P)[0] for c in rig.cams])
    est = []
    for _ in range(3000):
        X, cov = triangulate(rig.cams, uv0 + rng.normal(0, spec.noise_px, uv0.shape), spec.noise_px)
        est.append(X)
    est = np.array(est)
    sd = est.std(0)
    assert np.abs(est.mean(0) - P).max() < 4 * sd.max() / np.sqrt(len(est))  # unbiased (to 4 standard errors)
    assert np.sqrt(np.diag(cov)) == pytest.approx(sd, rel=0.06)
    scale = np.sqrt(np.outer(np.diag(cov), np.diag(cov)))  # (a covariance entry's sampling error: ≤ 2.6 % of this)
    assert np.abs(np.cov(est.T) - cov).max() < 0.1 * scale.max() and np.all(np.abs(np.cov(est.T) - cov) < 0.1 * scale)


def test_two_views_are_enough_and_more_help():
    rig = ring(ANCHOR)
    P = ANCHOR + [0.0, 0.0, 400.0]
    uv = np.array([c.project(P)[0] for c in rig.cams])
    X2, C2 = triangulate(rig.cams[:2], uv[:2], 0.4)
    X3, C3 = triangulate(rig.cams, uv, 0.4)
    assert X2 == pytest.approx(P, abs=1e-6) and X3 == pytest.approx(P, abs=1e-6)  # noiseless: exact
    assert np.trace(C3) < np.trace(C2)


def test_visibility_follows_the_field_of_view_and_the_apparent_size():
    cam = ring(ANCHOR).cams[0]
    ahead = cam.pos + 800 * cam.rot[2]
    assert cam.in_view(ahead, BALL_R)
    assert not cam.in_view(cam.pos - 800 * cam.rot[2], BALL_R)  # behind it
    assert not cam.in_view(cam.pos + 800 * cam.rot[2] + 900 * cam.rot[0], BALL_R)  # off to the side
    far = cam.pos + 20000 * cam.rot[2]  # 21 mm ball at 20 m: 1.4 px
    assert not cam.in_view(far, BALL_R) and cam.in_view(cam.pos + 3000 * cam.rot[2], BALL_R)
    assert cam.diameter(cam.pos + 1000 * cam.rot[2], BALL_R) == pytest.approx(2 * 648.3 * BALL_R / 1000, rel=2e-3)


def test_the_machine_hides_a_ball_from_a_camera_below_its_lid_and_a_ball_on_the_plate_is_seen():
    R, x = np.eye(3), np.zeros(3)
    ball = np.array([0.0, 0.0, 43.0 + BALL_R])  # resting on the plate top (43 mm above its origin)
    assert not blocked_by_machine([700.0, 0, 500.0], ball, R, x)
    assert blocked_by_machine([700.0, 0, -40.0], ball, R, x)  # a camera under the lid: through the machine
    assert not blocked_by_machine([700.0, 0, 300.0], ball, R, x)
    tilt = np.array([[np.cos(0.26), 0, np.sin(0.26)], [0, 1, 0], [-np.sin(0.26), 0, np.cos(0.26)]])  # 15°
    assert not blocked_by_machine([700.0, 0, 120.0], tilt @ [0, 0, 43.0 + BALL_R], tilt, x)  # on a tilted plate: the lid tilts with it
    assert not blocked_by_machine([-700.0, 0, 120.0], ball + [-100, 0, 0], R, x)  # outside the region: clear


def test_a_camera_in_the_way_hides_the_ball():
    a, b = np.array([700.0, 0, 500]), np.array([-700.0, 0, 500])
    mid = np.array([0.0, 0, 520])
    assert blocked_by_sphere(a, b, mid, 30) and not blocked_by_sphere(a, b, mid + [0, 0, 100], 30)
    assert not blocked_by_sphere(mid, b, mid, 30)  # from inside itself: not blocked by itself


class Fall:
    """A source: a ball dropped from rest above the plate, g only; time set by the test."""

    placed = True
    radius = BALL_R

    def __init__(self, z0=1500.0):
        self.t, self.z0 = 0.0, z0

    def ball(self):
        return np.array([20.0, 10.0, self.z0 - 0.5 * 9810 * self.t ** 2]), np.array([0.0, 0, -9810 * self.t])

    def plate(self):
        return np.eye(3), np.zeros(3)


def run(tr, src, T, dt=1e-3):
    out = []
    while src.t < T:
        src.t += dt
        out += tr.update()
    return out


def test_views_are_late_by_the_latency_and_come_in_order_of_arrival():
    for spec in (EXT3, EXT3_FAST):
        src = Fall()
        rig = ring(ANCHOR, spec)
        tr = ExtTracker(src, rig, seed=3)
        got = []
        while src.t < 0.4:
            src.t += 1e-3
            for v in tr.update():
                assert v.ready <= src.t + 1e-12  # nothing from the future
                assert v.ready == pytest.approx(v.t + spec.latency)
                got.append(v)
        assert [v.ready for v in got] == sorted(v.ready for v in got)
        assert max(v.t for v in got) <= 0.4 - spec.latency + 1e-3  # the last exposure to arrive is a latency old
        per = np.bincount([v.cam for v in got]) / (0.4 - spec.latency)
        assert per == pytest.approx([spec.fps] * 3, rel=0.06)


def test_each_camera_has_its_own_phase_and_a_view_is_the_ball_at_its_exposure_instant():
    src = Fall(z0=1000.0)
    tr = ExtTracker(src, ring(ANCHOR, EXT3_IDEAL), seed=5)
    assert len(set(np.round(tr.next, 6))) == 3  # three clocks
    views = [v for v in run(tr, src, 0.3) if v.px is not None]
    assert views
    for v in views[:20]:
        expect = np.array([20.0, 10.0, 1000.0 - 0.5 * 9810 * v.t ** 2])  # the exposure instant, not the step's
        assert v.truth == pytest.approx(expect, abs=0.01)
        cam = tr.rig.cams[v.cam]
        assert np.linalg.norm(cam.project(v.truth)[0] - v.px) < 5 * EXT3_IDEAL.noise_px
        assert v.direction == pytest.approx(cam.ray(v.px))


def test_a_ball_not_in_play_is_not_seen():
    src = Fall()
    src.placed = False
    tr = ExtTracker(src, ring(ANCHOR), seed=1)
    assert all(v.px is None for v in run(tr, src, 0.2))


def test_a_miscalibrated_rig_biases_the_rays_the_host_forms():
    src = Fall(z0=1200.0)
    rig = ring(ANCHOR)
    tr = ExtTracker(src, rig.perturbed(np.random.default_rng(0), 20.0, 1.0), rig, seed=2)
    views = [v for v in run(tr, src, 0.15) if v.px is not None]
    miss = [np.linalg.norm(np.cross(v.direction, v.truth - v.origin)) for v in views]  # distance from the host's ray to the ball
    assert max(miss) > 5.0  # mm: the calibration error shows
    tr2 = ExtTracker(Fall(z0=1200.0), rig, seed=2)
    views2 = [v for v in run(tr2, tr2.src, 0.15) if v.px is not None]
    assert max(np.linalg.norm(np.cross(v.direction, v.truth - v.origin)) for v in views2) < 3.0


def test_look_is_orthonormal_and_roll_turns_the_image():
    c = ExtCam.look([700, 0, 500], [0, 0, 500], 0.0)
    assert c.rot @ c.rot.T == pytest.approx(np.eye(3)) and np.linalg.det(c.rot) == pytest.approx(1)
    c90 = ExtCam.look([700, 0, 500], [0, 0, 500], 90.0)
    assert c90.rot[0] == pytest.approx(c.rot[1]) and c90.rot[1] == pytest.approx(-c.rot[0])  # a quarter turn
    up = c.project(np.array([0, 0, 800.0]))[0]
    assert up[1] < 480 and up[0] == pytest.approx(640)  # above the aim: higher in the image (smaller v)
    assert Machine().radius == 190.0
