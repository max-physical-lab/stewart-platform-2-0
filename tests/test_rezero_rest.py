"""host/calrun/rezero.py, the parts that need no machine: the at-rest check (_still), the leg validation and the state refusal.

The calibration math is in tests/test_rezero.py; here the session and the machine are fakes, so nothing is driven.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import rezero
from host.cal.camnoise import STILL


class _Clock:
    def __init__(self):
        self.slept = 0.0

    def sleep(self, seconds):
        self.slept += seconds


class _Machine:
    def __init__(self, reads, state="off"):
        self._reads, self.state = list(reads), state

    def status(self):
        q = self._reads.pop(0) if len(self._reads) > 1 else self._reads[0]
        return SimpleNamespace(q=np.asarray(q, float), state=self.state)


def _session(reads, state="off"):
    return SimpleNamespace(machine=_Machine(reads, state), clock=_Clock())


def test_a_still_machine_reads_back_its_second_angles():
    a = np.zeros(6)
    b = a + STILL / 4  # every leg drifted well under the threshold
    s = _session([a, b])
    assert np.array_equal(rezero._still(s), b)
    assert s.clock.slept == pytest.approx(0.3)


def test_a_leg_that_moved_is_named_and_no_zero_is_taken():
    a = np.zeros(6)
    b = a.copy()
    b[2] += np.radians(1.0)
    b[5] += np.radians(0.5)
    with pytest.raises(ValueError, match=r"legs \[2, 5\] are moving or unknown"):
        rezero._still(_session([a, b]))


def test_an_unknown_angle_is_not_at_rest():
    a = np.zeros(6)
    a[1] = np.nan
    with pytest.raises(ValueError, match=r"legs \[1\]"):
        rezero._still(_session([a, a.copy()]))


def test_legs_outside_the_six_are_refused_before_the_machine_is_read():
    with pytest.raises(ValueError, match="legs within 0-5"):
        rezero.rezero(None, np.zeros(6), [6])
    with pytest.raises(ValueError, match="legs within 0-5"):
        rezero.rezero(None, np.zeros(6), [])


def test_a_machine_that_is_neither_off_nor_stopped_is_refused():
    with pytest.raises(ValueError, match="not while run"):
        rezero.rezero(_session([np.zeros(6)], state="run"), np.zeros(6), [0])
