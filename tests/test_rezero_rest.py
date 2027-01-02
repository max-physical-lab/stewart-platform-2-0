"""host/calrun/rezero.py, the parts that need no machine: the at-rest check (_still), the leg validation and the state refusal.

The calibration math is in tests/test_rezero.py; here the session and the machine are fakes, so nothing is driven.
"""

from types import SimpleNamespace

import numpy as np
from host.calrun import zeroreads
from host.calrun import zerojournal
import pytest

from host.calrun import rezero
from host.link.calmodel import Calib
from host.cal.camnoise import STILL
from host.base.linkvocab import Status
from tests.machinestub import MachineStub


class _Clock:
    def __init__(self):
        self.slept = 0.0

    def now(self):
        return self.slept

    def sleep(self, seconds):
        self.slept += seconds


class _Machine(MachineStub):
    def __init__(self, reads, state="off"):
        super().__init__()
        self._reads, self.state, self._i = list(reads), state, 0

    def status(self):
        q = self._reads[self._i % len(self._reads)]  # (cycling: still() polls until its settling bound)
        self._i += 1
        return Status(np.zeros(6), np.asarray(q, float), state=self.state)


def _session(reads, state="off"):
    return SimpleNamespace(machine=_Machine(reads, state), clock=_Clock())


def test_a_still_machine_reads_back_its_second_angles():
    a = np.zeros(6)
    b = a + STILL / 4  # every leg drifted well under the threshold
    s = _session([a, b])
    assert np.array_equal(zeroreads.still(s), b)
    assert s.clock.slept == pytest.approx(0.3)


def test_a_leg_that_moved_is_named_and_no_zero_is_taken():
    a = np.zeros(6)
    b = a.copy()
    b[2] += np.radians(1.0)
    b[5] += np.radians(0.5)
    with pytest.raises(ValueError, match=r"legs \[2, 5\] are moving or unknown"):
        zeroreads.still(_session([a, b]))


def test_an_unknown_angle_is_not_at_rest():
    a = np.zeros(6)
    a[1] = np.nan
    with pytest.raises(ValueError, match=r"legs \[1\]"):
        zeroreads.still(_session([a, a.copy()]))


def test_legs_outside_the_six_are_refused_before_the_machine_is_read():
    with pytest.raises(ValueError, match="legs within 0-5"):
        rezero.rezero(None, np.zeros(6), [6])
    with pytest.raises(ValueError, match="legs within 0-5"):
        rezero.rezero(None, np.zeros(6), [])


def test_a_machine_that_is_neither_off_nor_stopped_is_refused():
    with pytest.raises(ValueError, match="not while run"):
        rezero.rezero(_session([np.zeros(6)], state="run"), np.zeros(6), [0])


def _write(op: dict | None, zeros: dict | None, new_zero: float) -> dict:
    """What the store's apply makes of a file whose leg 0 is written: `op` its journal entry, `zeros` the marker it holds, `new_zero` leg 0's zero."""
    doc = {"turns": [0] * 6, "zero": [0.25] * 6, "rev": 3, "zeros": zeros, "pending": op}
    new = Calib((1, 2, 3, 4, 5, 6), (1, 1, 1, 1, 1, 1), (2, 0, 0, 0, 0, 0), (new_zero,) + (0.25,) * 5)
    zerojournal.set_legs([0], new, None)(doc)
    return doc


def test_a_write_keeps_the_zeros_verdict_only_when_the_zeros_and_every_running_legs_whole_turn_are_as_they_were():
    """#728: ORIGIN gave a leg another whole turn than the board held (`k_of` is not `floor0`): its zeros read against a different turn, so the
    verdict of the file they replace says nothing of them, though the zero numbers are equal."""
    trusted = {"state": "trusted", "source": "vision", "rev": 3}
    same = {"k_of": {"0": 1}, "floor0": {"0": 1}}
    relabelled = {"k_of": {"0": 2}, "floor0": {"0": 1}}
    assert _write(same, trusted, 0.25)["zeros"] == trusted  # (the same zeros and the same turn: the verdict stays)
    got = _write(relabelled, trusted, 0.25)["zeros"]  # (the same zeros, another turn: doubted until a still reads them)
    assert got["state"] == "doubted" and got["rev"] == 4 and got["legs"] == [0]
    assert _write(same, trusted, 0.5)["zeros"]["state"] == "doubted"  # (another zero: doubted too)
