"""space/tracked_platform.py Platform.solve_many: each pose solved from the state the platform started in."""

import numpy as np
import pytest

from space.tracked_platform import Platform
from space.scene import load_scene

pytestmark = pytest.mark.usefixtures("js_meshes")  # decided at the JS's mesh margin (no slack)


@pytest.fixture(scope="module")
def scene():
    return load_scene()


def test_solve_many_is_each_solved_from_the_same_state(scene):
    P = Platform(scene.rig)
    P.solve([0, 0, 20, 0, 0, 0])
    poses = np.random.default_rng(1).normal(0, 3, (12, 6))
    s0 = P.save()
    many = P.solve_many(poses)
    assert np.array_equal(P.save()[0], s0[0]) and np.array_equal(P.save()[1], s0[1])  # left as it was
    for pose, r in zip(poses, many, strict=True):
        P.restore(s0)
        one = P.solve(pose)
        assert one.ok == r.ok and np.array_equal(one.q, r.q)
