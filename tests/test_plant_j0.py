"""Plant.set_j0 (mech/machine.py RecordedPlant's J0 what-if): the torque the drives apply is
J0·α for the new J0 in the kernel (Stepper.G) as in the Python step, bit for bit."""

import numpy as np
import pytest

from balance.servo import load
from mech.machine import RecordedPlant

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)


def _bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


@pytest.mark.parametrize("scale", [0.5, 2.0])
def test_j0_what_if_applies_the_new_j0_on_both_paths(scale):
    j0 = scale * load()[1]["j0"]
    ref, fast = RecordedPlant(None, fast=False, j0=j0), RecordedPlant(None, j0=j0)
    assert fast._stepper is not None
    assert ref.j0 == fast.j0 == j0 and fast._stepper.G[1] == j0  # stepper.J0: the constant the kernel's ctrl reads
    rng = np.random.default_rng(3)
    for k in range(40):
        x = rng.normal(0, 0.4, 6)
        for p in (ref, fast):
            p.f5(x, 3000, 0)
        for _ in range(25):
            ref.step()
            fast.step()
        assert _bits(ref.d.ctrl, fast.d.ctrl) and _bits(ref.d.qpos, fast.d.qpos) and _bits(ref.d.qvel, fast.d.qvel), k
        assert _bits(ref.alpha, fast.alpha), k
    assert np.abs(fast.alpha).max() > 0
    assert _bits(fast.d.ctrl, j0 * fast.alpha)  # the torque applied is the new J0's, not the bench's
    assert _bits(ref.lo, fast.lo) and _bits(ref.hi, fast.hi) and ref.peak == fast.peak == 0.0  # stats_from: inf
