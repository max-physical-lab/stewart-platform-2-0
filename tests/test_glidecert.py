"""catching/glidecert.py: the glide's tilt plan — each sample's level keeps the pivot's sweep where home.tilt allows
it, the profile changes by at most RATE (no step in a tick), and Balance's share plus the feedforward stay within it."""

import math
from types import SimpleNamespace

import numpy as np

from catching import glidecert, tiltcap
from catching.glidecert import DISK, LEVELS, GlideCert, under


def _g(cz=72.9):
    g = GlideCert.__new__(GlideCert)
    g.balance = SimpleNamespace(policy=SimpleNamespace(c=np.array([0.0, 0.0, cz])))
    return g


def test_a_level_keeps_the_pivots_sweep_within_the_table():
    base = np.column_stack([np.linspace(90, 0, 60), np.linspace(0, 10, 60), np.linspace(-5, 30, 60), np.zeros((60, 3))])
    best, _ = _g()._levels(base)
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


def test_the_ceiling_is_no_bound_only_over_balances_own_sweep():
    """`got` is the sweep's least cap at Balance's own cap (spec.tilt_max), wider than the 8° level's."""
    base = np.column_stack([np.linspace(90, 0, 40), np.zeros(40), np.linspace(-5, 30, 40), np.zeros((40, 3))])
    g = _g()
    g.balance.policy.spec = SimpleNamespace(tilt_max=12.0)
    _, got = g._levels(base)
    r = 72.9 * math.sin(math.radians(12.0))
    for b, c in zip(base, got):
        pts = [b] + [b + [r * math.cos(a), r * math.sin(a), 0, 0, 0, 0] for a in np.arange(DISK) * 2 * math.pi / DISK]
        assert c == tiltcap.cap_any(np.array(pts)).min()
