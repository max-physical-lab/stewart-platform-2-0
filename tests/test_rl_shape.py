"""A disk region (rl/shape.py): its shield's hypot(roll, pitch) holds the lean the disk certifies, the setpoint and the
residual kernel scale the tilt pair into it alike, extent reads the radius, and the oracle's authority bounds the tilt
together (a K_TILT-gon around the disk)."""

import math

import numpy as np

import rl.shape as S
from balance.envelope import lean
from rl.oracle import DT, G, K_TILT, Authority, Ball, solve
from rl.residual import _radial


def test_the_lean_is_inside_hypot():
    rng = np.random.default_rng(0)
    for r, p in rng.uniform(-20, 20, (5000, 2)):
        assert lean([0, 0, 0, r, p, 0]) <= math.hypot(r, p) + 1e-12


def test_disk_in_and_extent(monkeypatch):
    rng = np.random.default_rng(1)
    a = rng.uniform(-1, 1, (2000, 6))
    assert np.array_equal(S.disk_in(a), a)  # box A (the default region): as is
    assert np.array_equal(S.extent(a), np.abs(a))
    monkeypatch.setattr(S, "shape", lambda: "disk")
    got, n = S.disk_in(a), np.hypot(a[:, 3], a[:, 4])
    assert np.allclose(np.hypot(got[:, 3], got[:, 4]), np.minimum(n, 1.0), atol=1e-15)
    assert np.array_equal(got[n <= 1], a[n <= 1]) and np.array_equal(got[:, [0, 1, 2, 5]], a[:, [0, 1, 2, 5]])
    assert np.allclose(np.arctan2(got[:, 4], got[:, 3]), np.arctan2(a[:, 4], a[:, 3]))  # radial: the direction kept
    for v in a:  # the kernel's arithmetic, bit for bit
        w = v.copy()
        _radial(w)
        assert np.array_equal(w, S.disk_in(v))
    e = S.extent(a)
    assert np.array_equal(e[:, 3], n) and np.array_equal(e[:, 4], n)


def test_the_oracles_disk_binds_the_tilt_together():
    """A diagonal kick: a box gives both axes sin(cap) (√2 of it along the kick), a disk sin(cap) along any direction
    (the K_TILT-gon's vertex at 45°: 1/cos(π/K_TILT) of it); the plan's normal stays in the polygon."""
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    k[0, :2] = 500.0 / math.sqrt(2)
    grip = Ball(mu=10.0)
    box = solve(z, k, [0, 0], [0, 0], Authority.iso(10.0, 1e4, 1e7, 0.0, 0.0, 0.0), grip)
    disk = solve(z, k, [0, 0], [0, 0], Authority.iso(10.0, 1e4, 1e7, 0.0, 0.0, 0.0, disk=True), grip)
    v, s = 500.0 / 1.4, math.sin(math.radians(10.0))
    for got, a in ((box["m"], G * s * math.sqrt(2) / 1.4), (disk["m"], G * s / math.cos(math.pi / K_TILT) / 1.4)):
        assert 140 - v * v / (2 * a) - v * DT <= got <= 140 - v * v / (2 * a) + 1.0
    assert np.hypot(*disk["n"].T).max() <= s / math.cos(math.pi / K_TILT) + 1e-9
