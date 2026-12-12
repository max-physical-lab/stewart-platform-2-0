"""host/safety/powerview.py: the View's crank speed is the fastest of the legs that read, so one unread leg cannot hide a moving one."""

import numpy as np

from host.safety import powerrules as R
from host.safety import powerview


def test_one_unread_leg_does_not_hide_the_others_speed():
    qd = np.array([np.nan, 0.0, 2.0, 0.0, 0.0, 0.0])
    speed = powerview.fastest_crank(qd)
    assert speed == 2.0
    assert R.verdict("release", R.View("on", ("on",) * 6, False, 0x3F, crank_speed=speed), R.Ctx("real", R.PLATFORM)).code == "moving"


def test_no_leg_reading_is_no_speed():
    assert powerview.fastest_crank(np.full(6, np.nan)) is None
    assert powerview.fastest_crank(np.array([-3.0, 1.0, 0, 0, 0, 0])) == 3.0
