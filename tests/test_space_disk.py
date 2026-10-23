"""space/disk.py: the cover bound (reach) holds on sampled cells and is not vacuous without its translation and yaw
terms, and with half 0 the disk is balance/cone.py's own run, cell for cell (a fake wall)."""

import math
from typing import cast

import numpy as np

from balance import cone
from space import disk
from space.project import LADDER, ball_measure

C = np.array([0.0, 0.0, 72.8704])  # golf's pivot, mm
HOME = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])
RHO = 150.0


def _pose(q):
    th, ph, x, y, z, psi = q
    return disk.disk_pose(HOME, C, th, ph, [x, y, z, math.degrees(psi)])


def test_reach_bounds_a_cells_poses_from_their_nearest_corner():
    rng, short = np.random.default_rng(3), 0
    for _ in range(400):
        t0 = rng.uniform(0, math.radians(11))
        lo = np.array([t0, rng.uniform(0, 2 * math.pi), *rng.uniform(-2, 1.5, 3), rng.uniform(-0.05, 0.03)])
        hi = lo + np.array([*rng.uniform(1e-3, math.radians(1.5), 1), rng.uniform(1e-3, 0.8), *rng.uniform(1e-3, 1, 3),
                            rng.uniform(1e-4, 0.02)])
        h = (hi - lo) / 2
        r = disk.reach(h, hi[0], C, RHO)
        for _ in range(20):
            y = rng.uniform(lo, hi)
            k = np.where(y - lo <= h, lo, hi)  # the corner whose orthant holds y
            m = ball_measure(_pose(y) - _pose(k), RHO)
            assert m <= r * (1 + 1e-9), (lo, hi, y, m, r)
            short += m > r - (math.hypot(*h[2:5]) + (np.linalg.norm(C) + RHO) * h[5])  # the cone's terms alone fall short
    assert short > 0


class _Wall:
    """A fake wall on the lean: a node passes level k while θ ≤ (12 − 1.5·k)° (pure tilt nodes only)."""

    def __init__(self):
        self.c, self.got, self.stop, self.checks = C, {}, {}, 0

    def ok(self, th, k):
        return math.degrees(th) <= 12 - 1.5 * k

    def passes(self, *a):  # cone's (θ, φ, k) and disk's (key, k)
        th, k = (a[0], a[2]) if len(a) == 3 else (a[0][0], a[1])
        self.checks += 1
        return self.ok(th, k)


def test_half_zero_is_the_cone_run():
    for own in (True, False):
        for top in (8.0, 10.37, 11.5):
            w = _Wall()
            want = cone._cells(w, 1.5, RHO, math.radians(top), own)
            got = [disk.cells(cast(disk.Corners, w), root, 1.5, RHO, own) for root in disk.first_grid(math.radians(top), [0, 0, 0, 0])]
            assert sum(g[1] for g in got) == want[1]
            assert sorted((lo[0], lo[1], hi[0], hi[1]) for g in got for lo, hi in g[0]) == sorted(want[0])
    assert LADDER >= 1


def test_absorbed_translation_is_within_its_pad_of_the_centre():
    """--absorb: a pose with translation d is within pad (|half_xyz|) of the d = 0 pose at the same angles."""
    rng, half = np.random.default_rng(4), [0.5, 0.7, 0.3, 2.0]
    for _ in range(500):
        th, ph, psi = rng.uniform(0, math.radians(12)), rng.uniform(0, 2 * math.pi), rng.uniform(-2, 2)
        d = rng.uniform(-1, 1, 3) * half[:3]
        x0 = disk.disk_pose(HOME, C, th, ph, [0, 0, 0, psi])
        assert ball_measure(disk.disk_pose(HOME, C, th, ph, [*d, psi]) - x0, RHO) <= disk.pad(half, True) + 1e-12
    assert disk.pad(half, False) == 0.0
