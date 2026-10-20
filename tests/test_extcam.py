"""External cameras: geometry, triangulation, visibility, the tracker's clock, latency and motion (no plant)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from balance.extcam import (EXT3, EXT3_FAST, EXT3_IDEAL, LENSES, MODES, ExtCam, ExtSpec, fov_diag, preset, ring, rim,
                            triangulate)
from balance.extvis import PLATE_TOP, POSTS, Machine, blocked_by_machine, blocked_by_sphere, blocked_on_plate
from balance.exttrack import ExtTracker, rotate
from host.extfeed import ExtFeed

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


class Rise:
    """A source: a ball falling (g only) over the plate, which heaves and tilts (analytic) if asked."""

    placed = True
    radius = BALL_R

    def __init__(self, p0=(20.0, 10.0, 600.0), v0=(0.0, 0.0, 0.0), heave=0.0, tilt_deg=0.0, hz=3.0):
        self.t, self.p0, self.v0 = 0.0, np.array(p0), np.array(v0)
        self.heave, self.tilt, self.w = heave, tilt_deg, 2 * math.pi * hz
        self.origin = np.array([0.0, 0.0, 148.6])

    def ball(self):
        return self.p0 + self.v0 * self.t + [0, 0, -0.5 * G * self.t ** 2], self.v0 + [0, 0, -G * self.t]

    def _pose(self, t):
        a = math.degrees(math.radians(self.tilt) * math.sin(self.w * t))
        return tilt(a), self.origin + [0, 0, self.heave * math.sin(self.w * t)]

    def plate(self):
        return self._pose(self.t)

    def plate_vel(self):
        e = 1e-6
        (R1, x1), (R0, _) = self._pose(self.t + e), self._pose(self.t - e)
        dR = (R1 - R0) / (2 * e) @ self._pose(self.t)[0].T  # [w]x
        return (x1 - self._pose(self.t - e)[1]) / (2 * e), np.array([dR[2, 1], dR[0, 2], dR[1, 0]])


def run(tr, src, T, dt=1e-3):
    out = []
    while src.t < T:
        src.t += dt
        out += tr.update()
    return out


def test_views_are_late_by_the_latency_and_come_in_order_of_arrival():
    for spec in (EXT3, EXT3_FAST):
        src = Rise()
        tr = ExtTracker(src, ring(ANCHOR, spec), seed=3)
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


def test_a_view_is_the_ball_through_the_camera_at_the_plate_pose_of_its_exposure_instant():
    src = Rise(heave=25.0, tilt_deg=10.0)
    tr = ExtTracker(src, preset("ext3_ideal"), seed=5)
    assert len(set(np.round(tr.next, 6))) == 3  # three clocks
    views = [v for v in run(tr, src, 0.3) if v.px is not None]
    assert len(views) > 100
    moved = 0
    for v in views:
        R, x = src._pose(v.t)  # the plate then (exactly), not at the step the exposure was served on
        cam = tr.rig.cams[v.cam]
        p = src.p0 + [0, 0, -0.5 * G * v.t ** 2]
        assert v.truth == pytest.approx(p, abs=0.01)
        px = cam.project((p - x) @ R)[0]
        assert np.linalg.norm(px - v.px) < 5 * math.hypot(EXT3_IDEAL.noise_px, EXT3_IDEAL.blur_k * v.blur)
        assert v.mounted and v.origin == pytest.approx(cam.pos) and v.direction == pytest.approx(cam.ray(v.px), abs=1e-3)
        R2, x2 = src._pose(v.t + 0.0007)
        moved += np.linalg.norm(px - cam.project((p - x2) @ R2)[0]) > 0.3
    assert moved > 20  # (a 0.7 ms error in the pose's instant is a visible pixel error here)
    assert all(abs(v.pose_t - v.t) < 6 * EXT3_IDEAL.sync for v in views)


def test_a_fixed_rig_views_are_in_the_world_and_unaffected_by_the_plate():
    src = Rise(heave=25.0, tilt_deg=10.0)
    tr = ExtTracker(src, ring(ANCHOR, EXT3_IDEAL), seed=5)
    views = [v for v in run(tr, src, 0.2) if v.px is not None]
    assert views and not any(v.mounted for v in views)
    for v in views[:20]:
        assert v.pose_t == v.t and v.blur < 0.5  # (a static camera on a ball falling at ≤ 2 m/s: no blur)
        assert v.direction == pytest.approx(tr.rig.cams[v.cam].ray(v.px))


def test_blur_is_the_ball_crossing_the_image_during_the_exposure_and_a_smear_is_not_detected():
    spec = ExtSpec(exposure=0.004, noise_px=0.1)
    src = Rise(p0=(0.0, 0.0, 300.0))
    tr = ExtTracker(src, rim(spec), seed=1)
    src.t = 0.2
    R, x = src.plate()
    cam = tr.rig.cams[0].world(R, x)
    p, v = src.ball()
    u = p - cam.pos
    expect = spec.f * np.linalg.norm(np.cross(v, u / np.linalg.norm(u))) / np.linalg.norm(u) * spec.exposure
    b = tr._blur(cam, p, v, x, np.zeros(3), np.zeros(3))
    assert b == pytest.approx(expect, rel=1e-9) and b > 1.0
    w = np.array([20.0, 0, 0])  # a ball that rides the turning plate (rigid with the camera): no apparent motion at all
    assert tr._blur(cam, p, np.cross(w, p - x), x, np.zeros(3), w) == pytest.approx(0.0, abs=1e-9)
    assert tr._blur(cam, p, v, x, np.zeros(3), w) != pytest.approx(b, rel=1e-3)  # a turning plate enters the rate of a ball falling past it
    fast = Rise(p0=(0.0, 0.0, 300.0), v0=(0.0, 0.0, -9000.0))
    tr2 = ExtTracker(fast, rim(ExtSpec(exposure=0.02)), seed=1)  # a 20 ms exposure: every view is a streak
    assert not any(v.px is not None for v in run(tr2, fast, 0.1))


def test_a_ball_not_in_play_is_not_seen():
    src = Rise()
    src.placed = False
    tr = ExtTracker(src, preset("ext3"), seed=1)
    assert all(v.px is None for v in run(tr, src, 0.2))


def test_a_miscalibrated_mount_biases_the_rays_the_host_forms():
    rig = preset("ext3")
    src = Rise(p0=(0.0, 0.0, 500.0))
    tr = ExtTracker(src, rig.perturbed(np.random.default_rng(0), 5.0, 1.0), rig, seed=2)
    views = [v for v in run(tr, src, 0.15) if v.px is not None]
    R, x = src.plate()
    miss = [np.linalg.norm(np.cross(v.direction, (v.truth - x) @ R - v.origin)) for v in views]
    assert max(miss) > 3.0  # mm: the calibration error shows  # pyright: ignore[reportArgumentType]
    tr2 = ExtTracker(Rise(p0=(0.0, 0.0, 500.0)), rig, seed=2)
    views2 = [v for v in run(tr2, tr2.src, 0.15) if v.px is not None]
    assert max(np.linalg.norm(np.cross(v.direction, (v.truth - x) @ R - v.origin)) for v in views2) < 3.0  # pyright: ignore[reportArgumentType]


class Belief:
    """A host that believes the plate is at (R, x) (time-independent)."""

    t = 1.0

    def __init__(self, R, x):
        self.R, self.x = R, x

    def belief(self, t):
        return self.R, self.x


class Eats(ExtFeed):
    def __init__(self):
        self.rays = []
        self.flight = type("F", (), {"ray": lambda s, t, o, d, sg: self.rays.append((t, o, d, sg))})()  # pyright: ignore[reportAttributeAccessIssue]

    def _ext_ready(self):
        return True

    def _ext_done(self, now):
        pass


def test_the_host_puts_a_view_on_the_world_with_its_belief_of_the_plate():
    src = Rise(p0=(0.0, 0.0, 500.0))
    tr = ExtTracker(src, preset("ext3_ideal"), seed=2)
    views = [v for v in run(tr, src, 0.1) if v.px is not None]
    R, x = src.plate()
    e = Eats()
    for v in views:
        e.ext(v, Belief(R, x))
    miss = [np.linalg.norm(np.cross(d, v.truth - o)) for (t, o, d, sg), v in zip(e.rays, views)]
    assert max(miss) < 1.0  # an exact belief: the ray goes through the ball  # pyright: ignore[reportArgumentType]
    wrong = Eats()  # the plate really level but believed 1.5° about x: every ray is rotated with it
    for v in views:
        wrong.ext(v, Belief(tilt(1.5), x))
    miss2 = np.array([np.linalg.norm(np.cross(d, v.truth - o)) for (t, o, d, sg), v in zip(wrong.rays, views)])
    dist = np.array([np.linalg.norm(v.truth - o) for (t, o, d, sg), v in zip(wrong.rays, views)])
    assert miss2.mean() > 5.0 and np.all(miss2 < dist * math.radians(1.5) * 2.1 + 3.0)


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


def test_the_host_routes_a_frame_to_frame_and_an_external_view_to_ext():
    from types import SimpleNamespace  # noqa: PLC0415

    from balance.exttrack import View  # noqa: PLC0415
    from balance.sensor import Frame  # noqa: PLC0415
    from host.host import Host  # noqa: PLC0415

    got = []
    mode = SimpleNamespace(frame=lambda f, h: got.append(("frame", f)), ext=lambda v, h: got.append(("ext", v)))
    me = SimpleNamespace(mode=mode)
    fr, vw = Frame(0.0, 0.02, None, np.zeros(2)), View(0.0, 0.015, 0, None)
    Host.frame(me, fr)  # pyright: ignore[reportArgumentType]
    Host.frame(me, vw)  # pyright: ignore[reportArgumentType]
    assert got == [("frame", fr), ("ext", vw)]
    Host.frame(SimpleNamespace(mode=SimpleNamespace(frame=mode.frame)), vw)  # pyright: ignore[reportArgumentType]  # a mode without `ext`: ignored
    assert len(got) == 2
