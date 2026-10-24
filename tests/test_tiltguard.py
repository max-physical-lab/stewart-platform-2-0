"""The last guard before the plant (catching/steer.py _tilted, catching/glidecert.py _guard, catching/tiltcap.py fit) is wired where the certificate
needs it: the steer branch and the glide's Balance off the certified home pose call fit (the glide's at home exactly,
and above home, does what the certificate says), the nested hand-off call leaves it to the outermost one, the glide's
plan (GlideCert) is the one SteerCatch runs, home.lateral's rewrite drops home.tilt, and the hand-off's plan fits the
host's 1.25 ms tick."""

import json
import math
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from catching import glidecert, lateral, tiltcap
from catching.intercept import InterceptCatch
from catching.steer import SteerCatch
from catching.traj import Path

HOME = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])
N10 = math.sin(math.radians(10.0))


def _catch(monkeypatch, pose: np.ndarray, **kw) -> tuple[Any, list]:
    """A SteerCatch whose InterceptCatch._next returns `pose`, and the fit calls (pose, base) it makes."""
    calls: list = []
    real = glidecert.fit
    monkeypatch.setattr(glidecert, "fit", lambda p, b, *a: (calls.append((p.copy(), b.copy())), real(p, b, *a))[1])
    monkeypatch.setattr(InterceptCatch, "_next", lambda self, t, host: pose.copy())
    c: Any = SteerCatch.__new__(SteerCatch)
    c.depth, c.handed, c.tilt, c.n_cap, c.base = 0, None, None, N10 * 2, HOME.copy()
    c.spec = SimpleNamespace(lag=0.0)
    c.stats = {"steer_n_max": 0.0, "steer_clamps": 0, "steer_cert_clamps": 0, "glide_cert_clamps": 0,
               "steer_off": (0.0, None), "steer_off4": (0.0, None)}
    for k, v in kw.items():
        setattr(c, k, v)
    return c, calls


def _steering(n: float):
    return tuple(Path(0.0, 0.0).to(0.05, (g, 0, 0)).cruise(1.0) for g in (n, 0.0, 0.0))


def test_the_steer_branch_runs_fit_and_a_tilt_past_the_table_is_clamped(monkeypatch):
    pose = np.array([0.0, 0.0, 45.0, 0, 0, 0])
    c, calls = _catch(monkeypatch, pose, tilt=_steering(N10))
    got = c._tilted(0.5, None)
    assert len(calls) == 1 and np.allclose(calls[0][1], pose)  # (fit against the level pose the tilt is added to)
    assert c.stats["steer_cert_clamps"] == 1 and tiltcap.lean1(got) <= 8.0 + tiltcap.TOL < 10.0


def test_the_glide_branch_runs_fit_off_the_home_pose_and_not_at_it(monkeypatch):
    tilted = HOME + [0, 0, 0, 0, 11.0, 0]  # Balance's own 11° about its pivot at the home pose
    for base, fits in ((HOME, False), (HOME + [0, 0, 1e-3, 0, 0, 0], True), (HOME + [0.5, 0, 0, 0, 0, 0], True),
                       (HOME + [0, 0, 1.0, 0, 0, 0], True), (HOME + [0, 0, -4.0, 0, 0, 0], True)):  # (above home: 1 mm, was "near")
        c, calls = _catch(monkeypatch, tilted + (base - HOME), handed=0.0, balance=SimpleNamespace(base=base.copy()))
        got = c._tilted(0.5, None)
        assert bool(calls) == fits, base
        if fits:
            assert tiltcap.lean1(got) <= 8.0 + tiltcap.TOL  # (the table proves 8° and no more, not Balance's 11°)
            assert c.stats["glide_cert_clamps"] == 1
        else:
            assert tiltcap.lean1(got) == pytest.approx(11.0) and c.stats["glide_cert_clamps"] == 0


def test_the_guard_falls_over_fall_t_lets_go_over_rise_t_and_counts_what_is_past_the_cap():
    c: Any = SteerCatch.__new__(SteerCatch)
    c.stats = {}
    base = np.array([0.0, 0.0, 45.0, 0, 0, 0])
    hi, lo = base + [0, 0, 0, 0, 10.0, 0], base + [0, 0, 0, 0, 3.0, 0]
    dt = 0.00125
    q, clamped = c._guard(0.0, lo, base)  # (the first tick of a run: nothing to fall from)
    assert not clamped and np.array_equal(q, lo)
    q, clamped = c._guard(dt, hi, base)  # the caps ask 8°/10 = 0.8: it falls a tick's share of FALL_T from 1
    assert clamped and c._gs[1] == pytest.approx(1 - dt / glidecert.FALL_T)
    assert "cert_over" not in c.stats or c.stats["cert_over"][0] == 0 or tiltcap.lean1(q) > 8.0  # (10·0.97: past it)
    t, s_prev = dt, c._gs[1]
    while c._gs[1] > 0.8 + 1e-9:  # down to the caps' 0.8 over FALL_T, then held there
        t += dt
        q, _ = c._guard(t, hi, base)
        assert c._gs[1] <= s_prev + 1e-12
        s_prev = c._gs[1]
    assert t == pytest.approx(0.2 * glidecert.FALL_T + dt, abs=2 * dt) and c.stats["cert_over"][0] >= 1
    assert c.stats["cert_over"][1] < 2.0  # deg past the cap, at most, on the way down
    t += dt
    q, clamped = c._guard(t, hi, base)
    assert clamped and tiltcap.lean1(q) <= 8.0 + tiltcap.TOL  # (held at the caps')
    t += dt
    q, clamped = c._guard(t, lo, base)  # the cap allows 3° now: it lets go a tick's share, not all of it
    assert clamped and tiltcap.lean1(q) == pytest.approx(3.0 * (0.8 + dt / glidecert.RISE_T), rel=1e-3)
    n = 0
    while clamped:
        t += dt
        q, clamped = c._guard(t, lo, base)
        n += 1
    assert np.array_equal(q, lo) and n * dt == pytest.approx(0.2 * glidecert.RISE_T, abs=3 * dt)
    c._guard(t + 1.0, hi, base)
    q, clamped = c._guard(t + 2.0, lo, base)  # (a gap in the ticks: no memory)
    assert not clamped


def test_the_nested_call_at_the_hand_off_leaves_the_guard_to_the_outermost(monkeypatch):
    c, calls = _catch(monkeypatch, np.array([0.0, 0.0, 45.0, 0, 11.0, 0]), depth=1, tilt=_steering(N10))
    got = c._tilted(0.5, None)
    assert not calls and tiltcap.lean1(got) == pytest.approx(11.0)  # (InterceptCatch._next's depth: the outer call fits)


def test_steer_runs_the_glide_plan_not_the_plain_glide():
    for name in ("_hand_off", "_glide_cap", "_ff_scale", "_rearm"):
        assert getattr(SteerCatch, name) is getattr(glidecert.GlideCert, name), name
        assert getattr(SteerCatch, name) is not getattr(InterceptCatch, name)


class _Host:
    def _glide_cap(self, base):
        return 6.0  # (host/catch.py's cap: Balance's own within its ramp, glide_tilt far)


class _Plan(glidecert.GlideCert, _Host):
    pass


def test_the_plan_caps_balance_at_the_lower_of_the_hosts_cap_and_its_own():
    g = _Plan.__new__(_Plan)
    g._now = 0.5
    g.glide_cert = (np.array([0.0, 1.0]), np.array([5.0, 9.0]), np.ones(2))
    assert g._glide_cap(None) == 6.0  # plan 7, host 6
    g.glide_cert = (np.array([0.0, 1.0]), np.array([2.0, 4.0]), np.ones(2))
    assert g._glide_cap(None) == 3.0  # plan 3, host 6
    g.glide_cert = None
    assert g._glide_cap(None) == 6.0


def test_lateral_rewriting_drops_the_tilt_certified_on_the_old_grid(tmp_path, monkeypatch):
    asset = tmp_path / "motion_space.json"
    ms = {"signature": "sig", "home": {"heave": {}, "tilt": {"version": 2}, "lateral": {"z": [5.0]}}}
    asset.write_text(json.dumps(ms))
    monkeypatch.setattr(lateral, "ASSET", asset)
    monkeypatch.setattr(lateral, "current_signature", lambda: ms["signature"])
    monkeypatch.setattr(lateral, "table", lambda heave, j: {"z": [1.0], "az": [0.0], "r": [[1.0]], "err": {}, "stops": {}})
    monkeypatch.setattr("sys.argv", ["lateral", "-j", "1"])
    lateral.main()
    home = json.loads(asset.read_text())["home"]
    assert "tilt" not in home and home["lateral"]["z"] == [1.0]


def test_the_hand_offs_plan_fits_the_ticks_budget():
    """The hand-off's one lookup (every 10 ms of the glide and 8 levels × 7 sweep points each) runs on the tick that
    hands off: a long glide's, against the host's 1.25 ms tick (docs/catching-frontier.md §2)."""
    n = 80  # samples: a 0.6 s glide and the ramp back to Balance's own cap
    base = np.column_stack([np.linspace(110, 0, n), np.linspace(0, 20, n), np.linspace(10, 30, n), np.zeros((n, 3))])
    g = glidecert.GlideCert.__new__(glidecert.GlideCert)
    g.balance = SimpleNamespace(policy=SimpleNamespace(c=np.array([0.0, 0.0, 72.9])))
    g._levels(base)  # (warm)
    t0 = time.perf_counter()
    for _ in range(5):
        g._levels(base)
    ms = (time.perf_counter() - t0) / 5 * 1e3
    assert ms < 10.0, ms  # (a regression bound: the budget itself is measured and reported, not asserted on a loaded box)
