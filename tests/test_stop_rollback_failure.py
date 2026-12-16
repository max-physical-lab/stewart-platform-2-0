"""#209: a Stop admitted during a crank trim's file write voids the write; the undo that puts the file's zero back is itself refused while the
store lock is held by another writer. The reply must not say "retry" while the voided zero stays in the file: a busy undo is retried, and an
undo that cannot be written holds the machine and says so."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from host.cal import calhist, calib
from host.calrun import calwrites
from host.cal.calstore import CalStore
from tests.calfixtures import GOOD, cal_file as _cal_file_fixture
from tests.livestub import stops_for
from tests.test_calwrites import Machine, engine, verb

cal_file = _cal_file_fixture
STOP = {"type": "power", "action": "stop"}


def _trim_voided_while_the_lock_is_held(tmp_path, cal_file, monkeypatch, release_after: float | None):
    """A trim (leg 0) whose write is voided by a Stop; the store lock is taken by another writer when the write returns. With `release_after`
    the lock is freed that many seconds later (the undo may then be written); without it the lock stays held through the undo."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    real = calwrites.save_zero
    calls: list[str] = []
    held: list = []

    def write(base, zero, reason, geom=None, origin=None):
        calls.append(reason)
        doc = real(base, zero, reason, geom, origin)
        if (
            len(calls) == 1
        ):  # the trim's write: a Stop is admitted while it runs, and another writer takes the store lock
            stops.admit(id(STOP), "stop", True, STOP, frozenset())
            cm = calhist.flock(CalStore(cal_file).lock_path, 1.0, "test holds the lock for the undo")
            cm.__enter__()
            held.append(cm)
            if release_after is not None:
                threading.Timer(release_after, cm.__exit__, args=(None, None, None)).start()
        return doc

    monkeypatch.setattr(calwrites, "save_zero", write)
    try:
        res = verb(calwrites.trim, e, 0, 2.0, None, stops, stops.epoch - 1)  # the command was admitted before the Stop
    finally:
        for cm in held:
            cm.__exit__(None, None, None)
    return e, res


def test_a_refused_rollback_is_not_reported_as_retry_with_the_voided_zero_kept(tmp_path, cal_file, monkeypatch):
    e, res = _trim_voided_while_the_lock_is_held(tmp_path, cal_file, monkeypatch, release_after=None)
    zero_in_file = calib.load(cal_file).zero
    kept = abs(zero_in_file[0] - GOOD["zero"][0]) > 1e-9  # the voided trim's zero is still on disk
    assert not (kept and "retry" in res["msg"]), f"a voided write is kept and the reply says retry: {res}"
    assert res["ok"] is False
    if kept:  # an undo that cannot be written holds the machine: Enable is refused until the calibration is reloaded
        assert e.m.hold_enable and "cal_pending" in e.m.hold_enable


def test_a_busy_undo_is_retried_and_the_file_gets_its_zero_back(tmp_path, cal_file, monkeypatch):
    """The store lock is freed 0.6 s after the undo is refused: the undo retries and the file holds the zero it held before the trim."""
    e, res = _trim_voided_while_the_lock_is_held(tmp_path, cal_file, monkeypatch, release_after=0.6)
    assert res["ok"] is False and "retry" not in res["msg"], res
    assert calib.load(cal_file).zero == tuple(GOOD["zero"]), "the voided zero stayed in the file"
    assert getattr(e.m, "hold_enable", None) is None, "an undo that was written still holds Enable"
