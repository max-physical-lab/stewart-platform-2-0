"""catching/glidecert.py: the glide's tilt plan — each sample's level keeps the pivot's sweep where home.tilt allows
it, the profile changes by at most RATE (no step in a tick), and Balance's share plus the feedforward stay within it."""

import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from catching import glidecert, tiltcap
from catching.glidecert import DISK, LEVELS, GlideCert, under


def _g(cz=72.9):
    g = GlideCert.__new__(GlideCert)
    g.balance = SimpleNamespace(policy=SimpleNamespace(c=np.array([0.0, 0.0, cz])))
    return g


def test_a_level_keeps_the_pivots_sweep_within_the_table():
    base = np.column_stack([np.linspace(90, 0, 60), np.linspace(0, 10, 60), np.linspace(-5, 30, 60), np.zeros((60, 3))])
    best = _g()._levels(base)
    assert best.min() >= 0 and best.max() <= LEVELS[-1] and (best > 0).any()
    for b, L in zip(base, best):
        if L == 0:
            continue
        r = 72.9 * math.sin(math.radians(L))
        pts = [b] + [b + [r * math.cos(a), r * math.sin(a), 0, 0, 0, 0] for a in np.arange(DISK) * 2 * math.pi / DISK]
        assert tiltcap.cap_any(np.array(pts)).min() >= L - 1e-9


def test_the_profile_is_rate_limited_and_under():
    c = np.array([8, 8, 0, 8, 8, 3, 3, 90, 90, 1.0])
    u = under(c, 0.6)
    assert (u <= c).all() and (np.abs(np.diff(u)) <= 0.6 + 1e-12).all() and u[2] == 0.0
    assert glidecert.RATE * glidecert.DT <= 1.0  # (≤ 1° a 10 ms sample)


def test_nothing_is_planned_past_the_tables_8_whatever_balances_own_cap():
    """The old ceiling rule (a sweep at Balance's cap all at 8° meant "no bound") planned Balance's full 12° where the
    table proves 8°: the levels are the table's 1–8° and no more."""
    base = np.column_stack([np.linspace(90, 0, 40), np.zeros(40), np.linspace(-5, 30, 40), np.zeros((40, 3))])
    g = _g()
    g.balance.policy.spec = SimpleNamespace(tilt_max=12.0)
    best = g._levels(base)
    assert best.shape == (40,) and best.max() <= 8.0 and (best > 0).any()


class _Handed:
    """What InterceptCatch._hand_off leaves for GlideCert's: the glide's paths (a stub: set by the test)."""

    paths: Any

    def _hand_off(self, t, host, est):
        self.glide, self.glide_xy = self.paths[2], self.paths[:2]


class _Stub(GlideCert, _Handed):
    pass


def _handed(frm, t1=0.4, full=11.1):
    from catching.traj import Path

    g = _Stub.__new__(_Stub)
    g.base = np.array([0.0, 0.0, 30.0, 0, 0, 0])
    g.balance = SimpleNamespace(policy=SimpleNamespace(c=np.array([0.0, 0.0, 72.9]), spec=SimpleNamespace(tilt_max=full)))
    g.paths = (Path(frm[0], 0.0).to(t1, (0.0, 0, 0)), Path(frm[1], 0.0).to(t1, (0.0, 0, 0)), Path(frm[2], 0.0).to(t1, (30.0, 0, 0)))
    g._hand_off(0.0, None, {})
    return g, t1


def _allowed(g):
    ts, bal, scale = g.glide_cert
    from catching.glidecert import vec

    X, Y = vec(g.paths[0], ts), vec(g.paths[1], ts)
    ff = np.degrees(np.arcsin(np.clip(np.hypot(X[2], Y[2]) / 9810.0, 0.0, 0.2)))
    return ts, bal + ff * scale, np.column_stack([X[0], Y[0], vec(g.paths[2], ts)[0]])


def test_the_hand_off_plans_the_glide_within_8_off_home_and_balances_own_cap_at_it():
    for frm in ((12.0, 3.0, 24.0), (0.0, 0.0, 33.0), (2.0, 0.0, 30.0)):  # sideways and up; straight down from above home; 2 mm aside
        g, t1 = _handed(frm)
        ts, total, xyz = _allowed(g)
        home = np.array([0.0, 0.0, 30.0])
        at = (np.abs(xyz - home) <= 1e-6).all(axis=1)
        assert (total[~at] <= 8.0 + 1e-9).all(), (frm, total[~at].max())  # (near home but not at it, above it: the table's)
        assert at[-1] and total[at].max() == pytest.approx(11.1)  # and Balance's own once it is there (ramped in)
        assert (np.abs(np.diff(total)) <= glidecert.RATE * glidecert.DT + 1e-9).all()
        first = ts[at][0]  # (the ramp to it starts HOME_HOLD after the base arrived: the tick sees the base a LAG before the setpoint)
        assert (total[at & (ts <= first + glidecert.HOME_HOLD - 1e-9)] <= 8.0 + 1e-9).all()
        assert ts[0] == 0.0 and ts[-1] >= t1 + 11.1 / glidecert.RATE  # (the plan runs on until the cap is back to full)
