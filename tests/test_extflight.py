"""The flight filter fed rays (host/flightobs.py): convergence, causality, late arrivals, told state; no plant."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.extcam import EXT3, EXT3_FAST, preset, ring
from balance.exttrack import ExtTracker
from catching.flight import fly
from host.flight import Flight, FlightSpec

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
BALL = BALLS["golf"]
ANCHOR = np.array([0.0, 0.0, 191.6])
G = 9810.0


class Throw:
    """A source: a free flight (drag, catching/flight.py) from p0, v0 (world mm, mm/s), a kick dv at t_kick."""

    placed = True
    radius = BALL.radius * 1e3

    def __init__(self, p0, v0, kick=None):
        self.t = 0.0
        self.kick = kick
        self.legs = []
        p, v = np.asarray(p0, float), np.asarray(v0, float)
        events = [(0.0, np.zeros(3))] + ([kick] if kick else [])
        for k, (tk, dv) in enumerate(events):
            if k:
                p, v = self._at(self.legs[-1], tk), self._vel(self.legs[-1], tk) + dv
            t, ps, vs = fly(p * 1e-3, v * 1e-3, BALL, dt=1e-4, t_max=1.0)
            self.legs.append((tk, t, ps[:, 0] * 1e3, vs[:, 0] * 1e3))
        self.kick_t = kick[0] if kick else np.inf

    @staticmethod
    def _at(leg, tq):
        t0, t, ps, _ = leg
        return np.array([np.interp(tq - t0, t, ps[:, i]) for i in range(3)])

    @staticmethod
    def _vel(leg, tq):
        t0, t, _, vs = leg
        return np.array([np.interp(tq - t0, t, vs[:, i]) for i in range(3)])

    def _leg(self):
        return self.legs[-1] if self.t >= self.kick_t else self.legs[0]

    def ball(self):
        leg = self._leg()
        return self._at(leg, self.t), self._vel(leg, self.t)

    def plate(self):
        return np.eye(3), np.zeros(3)

    def plate_vel(self):
        return np.zeros(3), np.zeros(3)


def cam():
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


def flight(spec=FlightSpec()):
    c = cam()
    return Flight(c, BALL, lambda t: (c.center[2] + c.plate_top - 800.0, 0.0), spec)


def views(src, tracker, T, dt=1e-3):
    """[(host time, View)] as they reach the host."""
    out = []
    while src.t < T:
        src.t += dt
        out += [(src.t, v) for v in tracker.update()]
    return out


def throw():
    return Throw([60.0, -30.0, 900.0], [-150.0, 80.0, 400.0])


def feed(f, vs, upto=np.inf):
    for t, v in vs:
        if t <= upto and v.px is not None:
            f.ray(v.t, v.origin, v.direction, v.sigma)


def test_rays_from_three_cameras_converge_on_the_flight_and_are_not_overconfident():
    nees, svz = [], []
    for seed in range(8):
        src = throw()
        tr = ExtTracker(src, ring(ANCHOR, EXT3_FAST), seed=seed)
        f = flight()
        vs = views(src, tr, 0.25)
        feed(f, vs)
        est = f.at(f.t)
        # truth at the filter's time (the last exposure)
        pt = Throw._at(src.legs[0], f.t)
        vt = Throw._vel(src.legs[0], f.t)
        e = np.concatenate([est["pos"] - pt, est["vel"] - vt])
        nees.append(e @ np.linalg.solve(f.P, e))  # 6-dof
        svz.append(est["sigma_vz"])
        assert np.abs(e[:3]).max() < 3.0 and np.abs(e[3:]).max() < 120.0
    assert np.mean(nees) < 9.0  # chi2 with 6 dof has mean 6: conservative is fine, overconfident (≫ 6) is not
    assert max(svz) < 80.0


class Belief:
    t = 1.0

    def belief(self, t):
        return np.eye(3), np.zeros(3)


def test_rim_cameras_on_the_plate_track_a_throw_through_the_hosts_belief_of_the_plate():
    from host.extfeed import ExtFeed  # noqa: PLC0415

    class Mode(ExtFeed):
        def __init__(self, f):
            self.flight = f

        def _ext_ready(self):
            return True

        def _ext_done(self, now):
            pass

    src = Throw([20.0, -10.0, 460.0], [-80.0, 60.0, 300.0])
    tr = ExtTracker(src, preset("ext3_fast"), seed=3)
    f = flight()
    m = Mode(f)
    n = 0
    while src.t < 0.2:
        src.t += 1e-3
        for v in tr.update():
            n += v.px is not None
            m.ext(v, Belief())
    est = f.at(f.t)
    pt, vt = Throw._at(src.legs[0], f.t), Throw._vel(src.legs[0], f.t)
    assert n > 100 and est["ok"]
    assert np.abs(est["pos"] - pt).max() < 3.0 and np.abs(est["vel"] - vt).max() < 150.0 and est["sigma_vz"] < 80.0


def test_one_camera_alone_never_fixes_the_ball_and_two_do():
    src = throw()
    tr = ExtTracker(src, ring(ANCHOR, EXT3_FAST), seed=1)
    vs = views(src, tr, 0.1)
    f = flight()
    feed(f, [(t, v) for t, v in vs if v.cam == 0])
    assert f.x is None
    f = flight()
    feed(f, [(t, v) for t, v in vs if v.cam in (0, 1)])
    assert f.x is not None and f.n >= 1
    pt = Throw._at(src.legs[0], f.t)
    assert np.abs(f.x[:3] - pt).max() < 40.0  # a first fix is good to the exposures' difference, the filter then does the rest


def test_nothing_from_the_future_reaches_the_filter():
    """Kick the ball at t = 0.1: the host's estimates until the first view of it (exposed after 0.1) arrives are identical."""
    spec = EXT3
    base, kicked = throw(), Throw([60.0, -30.0, 900.0], [-150.0, 80.0, 400.0], kick=(0.1, np.array([0.0, 0.0, 1500.0])))
    runs = []
    for src in (base, kicked):
        tr = ExtTracker(src, ring(ANCHOR, spec), seed=4)
        f, hist = flight(), []
        while src.t < 0.2:
            src.t += 1e-3
            for v in tr.update():
                assert v.ready <= src.t + 1e-12
                if v.px is not None:
                    f.ray(v.t, v.origin, v.direction, v.sigma)
            hist.append((src.t, None if f.x is None else np.concatenate([f.x, f.P.ravel()])))
        runs.append(hist)
    before = [(a, b) for (t, a), (_, b) in zip(*runs) if t < 0.1 + spec.latency - 1e-9]
    assert before and all((a is None and b is None) or np.array_equal(a, b) for a, b in before)
    after = [(a, b) for (t, a), (_, b) in zip(*runs) if t > 0.1 + spec.latency + 0.03 and a is not None]
    assert any(not np.array_equal(a, b) for a, b in after)  # (and the kick does show once it can)


def test_views_out_of_exposure_order_are_put_back_in_order():
    src = throw()
    tr = ExtTracker(src, ring(ANCHOR, EXT3_FAST), seed=2)
    vs = [v for _, v in views(src, tr, 0.15) if v.px is not None]
    inorder = sorted(vs, key=lambda v: v.t)
    late = sorted(vs, key=lambda v: v.t + (0.03 if v.cam == 0 else 0.0))  # camera 0 is 30 ms behind the others
    assert [v.t for v in late] != [v.t for v in inorder]

    def run(order, keep):
        f = flight()
        f.keep(keep)
        for v in order:
            f.ray(v.t, v.origin, v.direction, v.sigma)
        return f

    a, b = run(inorder, 0.12), run(late, 0.12)
    assert b.x is not None and a.t == pytest.approx(b.t)
    assert b.x == pytest.approx(a.x, abs=1e-6) and b.P == pytest.approx(a.P, rel=1e-6, abs=1e-6)
    c = run(late, 0.0)  # without the memory a late view is applied in the wrong order: not the same
    assert c.x is not None and not np.allclose(c.x, a.x, atol=1e-6)  # pyright: ignore[reportArgumentType]


def test_the_memory_changes_nothing_when_views_arrive_in_order():
    src = throw()
    tr = ExtTracker(src, ring(ANCHOR, EXT3), seed=6)
    vs = [v for _, v in views(src, tr, 0.2) if v.px is not None]
    a, b = flight(), flight()
    b.keep(0.12)
    for v in vs:
        a.ray(v.t, v.origin, v.direction, v.sigma)
        b.ray(v.t, v.origin, v.direction, v.sigma)
    assert np.array_equal(a.x, b.x) and np.array_equal(a.P, b.P) and a.n == b.n  # pyright: ignore[reportArgumentType]


def test_a_frame_is_the_same_arithmetic_with_or_without_the_memory():
    """host/flight.py frame(): the digest of its state after a synthetic flight, off and on `keep`."""
    from tests.test_catch_host import _frames

    c = cam()
    top = c.center[2] + c.plate_top
    R = np.eye(3)
    fr = _frames(c, BALL, [20.0, -10, top + 300], [100.0, 0, -500], np.arange(0, 0.12, 1 / 120), R, np.random.default_rng(0))
    a, b = flight(), flight()
    b.keep(0.12)
    for f, _ in fr:
        a.frame(f, R)
        b.frame(f, R)
    assert np.array_equal(a.x, b.x) and np.array_equal(a.P, b.P) and (a.n, a.bounces, a.seen) == (b.n, b.bounces, b.seen)  # pyright: ignore[reportArgumentType]


def test_a_told_state_is_carried_not_corrected_until_the_first_contact():
    src = throw()
    tr = ExtTracker(src, ring(ANCHOR, EXT3_FAST), seed=3)
    p0, v0 = src.ball()
    f = flight()
    f.seed(0.0, p0, v0, 0.5, 2.0, 3)
    g = flight()
    g.seed(0.0, p0, v0, 0.5, 2.0, 3)
    f.frozen = True
    vs = views(src, tr, 0.12)
    feed(f, vs)
    feed(g, vs)
    pred = flight()
    pred.seed(0.0, p0, v0, 0.5, 2.0, 3)
    held = pred.at(f.t)
    assert f.x == pytest.approx(held["pos"].tolist() + held["vel"].tolist(), abs=1e-9)  # the nominal flight, to the last exposure
    assert not np.allclose(g.x, f.x, atol=1e-9)  # (the unfrozen one took the views)  # pyright: ignore[reportArgumentType]
    assert f.n > 3 and f.seen == pytest.approx(g.seen)


def test_a_landed_ball_seen_hopping_by_rays_is_released():
    c = cam()
    zs = c.center[2] + c.plate_top
    f = Flight(c, BALL, lambda t: (zs, 0.0))
    r = BALL.radius * 1e3
    p = np.array([0.0, 0.0, zs + r])
    f.seed(0.0, p, np.zeros(3), 0.5, 5.0, 3)
    f.landed = True
    cams = ring(ANCHOR, EXT3).cams
    for k in range(2):  # both cameras see the ball 12 mm above the plate (hopping), several times
        for j, cm in enumerate(cams[:2]):
            d = (p + [0, 0, 12.0] - cm.pos)
            f.ray(0.004 * (2 * k + j) + 0.004, cm.pos, d / np.linalg.norm(d), 0.4 / EXT3.f)
    assert not f.landed
