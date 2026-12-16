"""#212: a crank trim voided by a Stop during its write is rolled back to the zero the file held before, byte for byte. The rollback used to
go through degrees (radians -> degrees -> radians), so a zero of -0.1 rad came back as -0.10000000000000002 (one ulp per rollback)."""

from __future__ import annotations

from types import SimpleNamespace

from host.cal import calib
from host.calrun import calwrites
from tests.calfixtures import GOOD, cal_file as _cal_file_fixture
from tests.livestub import stops_for
from tests.test_calwrites import Machine, engine, verb

cal_file = _cal_file_fixture


def test_a_voided_crank_trim_rolls_the_file_zero_back_byte_for_byte(tmp_path, cal_file, monkeypatch):
    before = calib.load(cal_file).zero
    assert before[5] == GOOD["zero"][5] == -0.1
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    real = calwrites.save_zero
    calls: list[str] = []

    def write(base, zero, reason, geom=None, origin=None):
        calls.append(reason)
        doc = real(base, zero, reason, geom, origin)
        if (
            len(calls) == 1
        ):  # the trim's write: a Stop is admitted DURING it (after the precheck, before the publish, #264)
            stop = {"type": "power", "action": "stop"}
            stops.admit(id(stop), "stop", True, stop, frozenset())
        return doc

    monkeypatch.setattr(calwrites, "save_zero", write)
    epoch = stops.epoch  # (the trim is admitted now: the Stop above comes after it, during its write)
    res = verb(calwrites.trim, e, 5, 2.0, None, stops, epoch)
    assert res["ok"] is False and len(calls) == 2, (res, calls)  # the trim's write, then its undo
    assert calib.load(cal_file).zero == before, "the rollback did not write the zero the file held before the trim"
