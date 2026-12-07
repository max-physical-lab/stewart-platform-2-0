"""Round 18 #207/#208/#209: a Stop admitted while a re-zero runs leaves one consistent state. The re-zero holds the engine's (or runner's) lock for
its whole round, so a Stop's hold waits for it: the zero completes (the file, the session's calibration, host.cal, zeros_unverified and the
journal agree) and no stray hold_enable refuses Enable. A Stop admitted before the re-zero's check refuses it, and nothing moves."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calwrites, rezero
from host.cal import calib
from host.cal.calstore import CalStore
from host.served.stopadmission import StopAdmission, TrimFreeze
from tests.livestub import session_stub
from tests.calfixtures import cal_file as _cal_file_fixture

cal_file = _cal_file_fixture
STOP = {"type": "power", "action": "stop"}


class _Machine:
    def __init__(self, calib_):
        self.calib = calib_
        self.hold_enable = None
        self.zeros_unverified = None
        self.zeros_accuracy = None
        self.origins: list = []
        self.q = np.zeros(6)
        self.on_origin = None

    def status(self):
        return SimpleNamespace(state="off", q=self.q.copy(), now=0.0)

    def origin(self, k_of, origin=None):
        self.origins.append(dict(k_of))
        if self.on_origin is not None:
            self.on_origin()


def _session(cal_path):
    c = calib.load(cal_path)
    m = _Machine(c)
    host = SimpleNamespace(cal=None, trim_frozen=False)
    session = session_stub(
        machine=m, calib_path=cal_path, geom=None, keeper=None, calib=c, host=host, clock=SimpleNamespace(sleep=lambda s: None)
    )  # (runner and log: the served session's surface)
    live = SimpleNamespace(session=session, vision=None)
    live.stops = StopAdmission(TrimFreeze(live), run=lambda msg: None, answer=lambda p, mm, why: None, start=lambda fn: None)
    return session, live


def _reads(session, truth_deg, monkeypatch):
    """The G474's STATUS after ORIGIN: the leg reads the truth it was told (the zero is the one plan makes)."""
    truth = np.radians(np.asarray(truth_deg, float))
    monkeypatch.setattr(rezero, "still", lambda s, seconds=0.3: np.zeros(6))

    def read_after(s, sent_after, wait=0.0):
        _, new = rezero.plan(session.machine.calib, np.zeros(6), truth, [0])
        return truth - new.zero_error

    monkeypatch.setattr(rezero, "read_after", read_after)


def _consistent(session, cal_path) -> None:
    doc = CalStore(cal_path).read()
    assert "pending" not in doc, "the journal is still open"
    assert session.calib.rev == doc["rev"], "the session's calibration rev does not follow the file"
    assert session.machine.calib.rev == doc["rev"]
    host_zero = session.host.cal
    file_zero = np.asarray(doc["zero"], float)
    if host_zero is None:
        assert np.allclose(file_zero, 0.0) or np.allclose(file_zero, session.calib.zero_error), "host.cal is unset while the file holds a zero"
    else:
        assert np.allclose(np.asarray(host_zero, float), session.calib.zero_error), "host.cal and the session's zero disagree"


def test_a_stop_admitted_during_the_round_discards_the_zero_and_leaves_consistent_state(cal_file, monkeypatch):
    """#230: a Stop admitted after ORIGIN, before the publish, is in the staged phase: the zero is discarded (the file, the session and host.cal
    go back, the journal is closed, the G474's ORIGIN is undone); no stray hold is set; the Stop stands."""
    session, live = _session(cal_file)
    _reads(session, [0.0] * 6, monkeypatch)
    before = CalStore(cal_file).read()
    m = session.machine
    fired: list = []

    def stop_once():  # (the revert's own ORIGIN calls on_origin too: the Stop is admitted once)
        if not fired:
            fired.append(True)
            live.stops.admit(1, "stop", True, STOP, frozenset())

    m.on_origin = stop_once  # a Stop admitted after the check, before the publish
    stops = live.stops
    with pytest.raises(ValueError):
        calwrites.zero_from_truth(session, [0], [0.0] * 6, session.calib.rev, False, "manual", 10.0, stops=stops, epoch=stops.epoch)
    doc = CalStore(cal_file).read()
    assert "pending" not in doc, "the journal is still open"
    assert doc["turns"] == before["turns"] and np.allclose(doc["zero"], before["zero"]), "the file kept the discarded zero"
    assert session.calib.rev == doc["rev"], "the session's calibration rev does not follow the file"
    assert stops.epoch == 1, "the Stop was not admitted"


def test_a_zero_admitted_before_a_stop_is_refused_before_it_moves(cal_file, monkeypatch):
    """The Stop count is checked before the round's first move: a zero admitted before a Stop moves nothing, and the file is as it was."""
    session, live = _session(cal_file)
    _reads(session, [0.0] * 6, monkeypatch)
    before = CalStore(cal_file).rev()
    epoch = live.stops.epoch
    live.stops.admit(1, "stop", True, STOP, frozenset())
    with pytest.raises(ValueError, match="Stop came"):
        calwrites.zero_from_truth(session, [0], [0.0] * 6, session.calib.rev, False, "manual", 10.0, stops=live.stops, epoch=epoch)
    assert session.machine.origins == [], "the G474 was told to relabel after a Stop"
    assert CalStore(cal_file).rev() == before and session.machine.hold_enable is None


def test_an_undo_after_a_landed_commit_is_not_attempted(cal_file, monkeypatch):
    """#208: once the commit landed (the journal closed), a later failure in the round is not undone: _undo would abort a closed journal and hold
    Enable. The failure is raised as it is."""
    session, live = _session(cal_file)
    undone: list = []

    def failing_round(*a, **k):
        op = a[2]  # _Operation
        op.committed = True  # what _commit_zero sets once the file took the operation
        raise RuntimeError("a failure after the commit")

    monkeypatch.setattr(rezero, "zero_round", failing_round)
    monkeypatch.setattr(rezero, "undo", lambda *a, **k: undone.append(a))
    monkeypatch.setattr(rezero, "still", lambda s, seconds=0.3: np.zeros(6))
    with pytest.raises(RuntimeError, match="after the commit"):
        rezero.rezero(session, np.zeros(6), [0], path=cal_file)
    assert undone == [], "an undo ran after the commit landed"
    assert session.machine.hold_enable is None


def test_a_stop_voided_zero_commit_holds_no_enable_and_leaves_the_journal_closed(cal_file, monkeypatch):
    """#208: a Stop voids the zero's commit. The voiding restores the file and closes the journal (its last_abort names the operation), then the
    commit raises. The undo must not abort that entry again (Conflict: no pending operation), which held Enable as a 'rollback failed'.
    Enable is admitted and the journal is closed."""
    session, live = _session(cal_file)
    _reads(session, [0.0] * 6, monkeypatch)
    monkeypatch.setattr(rezero, "still", lambda s, seconds=0.3: np.zeros(6))

    class Voided(Exception):
        pass

    def voided_commit(self, op_id, *a, **k):
        self.abort(op_id, "host:rezero", "voided by a Stop", rolled_back=True, origin=k.get("origin"))
        raise Voided("the Stop voided the commit")

    monkeypatch.setattr(CalStore, "commit", voided_commit)
    with pytest.raises(Voided):
        rezero.rezero(session, np.zeros(6), [0], path=cal_file)
    assert session.machine.hold_enable is None, f"Enable held: {session.machine.hold_enable}"
    assert "pending" not in CalStore(cal_file).read(), "the journal is still open"


def _file_zeros_pending(cal_path) -> str | None:
    """The reason the file leaves a zero unchecked (zerocheck.flags: the safety refusal, else the accuracy flag), or None."""
    from host.calrun import zerocheck

    safety, accuracy = zerocheck.flags(CalStore(cal_path).read().get("zeros"))
    return safety or accuracy


def test_repro_207_a_stop_voiding_a_committed_zero_restores_host_cal_and_zeros(cal_file, monkeypatch):
    """#207 (reproduction): the Stop is admitted after the file took the zero, before its publish. The voided commit must leave the running
    zero (host.cal), the machine's zeros_unverified and the file's zeros marker as they were before it."""
    session, live = _session(cal_file)
    _reads(session, [0.0] * 6, monkeypatch)
    pre_zeros = CalStore(cal_file).read().get("zeros")
    real_commit = CalStore.commit

    def commit_then_stop(self, op_id, *a, **k):
        doc = real_commit(self, op_id, *a, **k)
        live.stops.admit(1, "stop", True, STOP, frozenset())  # the Stop lands between the file's write and the publish's check
        return doc

    monkeypatch.setattr(CalStore, "commit", commit_then_stop)
    epoch = live.stops.epoch
    with pytest.raises(ValueError, match="Stop came"):
        rezero.rezero(session, np.radians([0.1, 0, 0, 0, 0, 0]), [0], path=cal_file, stops=live.stops, epoch=epoch)
    assert session.host.cal is None, "host.cal kept the voided zero"
    assert session.machine.zeros_unverified == _file_zeros_pending(cal_file), "the machine and the file disagree on the zeros check"
    assert CalStore(cal_file).read().get("zeros") == pre_zeros, "the file's zeros marker was not restored"


def test_repro_207_a_publish_that_fails_after_host_cal_is_set_is_reverted_in_full(cal_file, monkeypatch):
    """#207 (reproduction): the publish sets host.cal and zeros_unverified, then the caller's part of the publish raises. The revert must put
    back every piece the publish changed, not just the file and the calibration."""
    session, live = _session(cal_file)
    _reads(session, [0.0] * 6, monkeypatch)
    pre_zeros = CalStore(cal_file).read().get("zeros")

    def boom():
        raise RuntimeError("the caller's publish fails")

    with pytest.raises(RuntimeError, match="caller's publish"):
        rezero.rezero(session, np.radians([0.1, 0, 0, 0, 0, 0]), [0], path=cal_file, publish_hook=boom)
    assert session.host.cal is None, "host.cal kept the reverted zero"
    assert session.machine.zeros_unverified == _file_zeros_pending(cal_file), "the machine and the file disagree on the zeros check"
    assert CalStore(cal_file).read().get("zeros") == pre_zeros, "the file's zeros marker was not restored"
    assert session.machine.hold_enable is None
