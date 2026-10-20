"""The external cameras' tracker: latency, order, the plate pose at the exposure instant, blur, miscalibration, host routing (no plant)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from balance.extcam import EXT3, EXT3_FAST, EXT3_IDEAL, ExtSpec, preset, ring, rim
from balance.exttrack import ExtTracker
from host.extfeed import ExtFeed

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
ANCHOR = np.array([0.0, 0.0, 191.6])
BALL_R = 21.35
G = 9810.0


def tilt(a_deg: float, axis=0) -> np.ndarray:
    a = math.radians(a_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]]) if axis == 0 else np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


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
