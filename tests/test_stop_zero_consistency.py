"""#207/#208: a re-zero that fails late leaves one consistent state (the file, the session's calibration, host.cal, zeros_unverified and the journal
agree) and no stray hold_enable that refuses Enable. What a Stop makes of one is tests/test_stop_rule.py's."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from host.calrun import zeroreads
from host.calrun import zerojournal
import pytest

from host.calrun import rezero
from host.cal import calib
from host.cal.calstore import CalStore
from host.served.stopadmission import StopAdmission, TrimFreeze
from tests.livestub import live_stub, session_stub
from tests.calfixtures import cal_file as _cal_file_fixture
from host.base.linkvocab import Status
from tests.machinestub import MachineStub

cal_file = _cal_file_fixture


class _Machine(MachineStub):
    def __init__(self, calib_):
        super().__init__()
        self.calib = calib_
        self.hold_enable = None
        self.zeros_unverified = None
        self.origins: list = []
        self.q = np.zeros(6)

    def status(self):
        return Status(np.zeros(6), self.q.copy(), state="off", now=0.0)

    def origin(self, k_of, origin=None):
        self.origins.append(dict(k_of))


def _session(cal_path):
    c = calib.load(cal_path)
    m = _Machine(c)
    host = SimpleNamespace(cal=None, trim_frozen=False)
    session = session_stub(
        machine=m,
        calib_path=cal_path,
        geom=None,
        keeper=None,
        calib=c,
        host=host,
        clock=SimpleNamespace(sleep=lambda s: None),
    )  # (runner and log: the served session's surface)
    live = live_stub(session=session, vision=None)
    live.stops = StopAdmission(
        TrimFreeze(live), run=lambda msg: None, answer=lambda p, mm, why: None, start=lambda fn: None
    )
    return session, live


def _reads(session, truth_deg, monkeypatch):
    """The G474's STATUS after ORIGIN: the leg reads the truth it was told (the zero is the one plan makes)."""
    truth = np.radians(np.asarray(truth_deg, float))
    monkeypatch.setattr(zeroreads, "still", lambda s, seconds=0.3: np.zeros(6))

    def read_after(s, sent_after, wait=0.0):
        _, new = rezero.plan(session.machine.calib, np.zeros(6), truth, [0])
        return truth - new.zero_error

    monkeypatch.setattr(zeroreads, "read_after", read_after)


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
    monkeypatch.setattr(zerojournal, "undo", lambda *a, **k: undone.append(a))
    monkeypatch.setattr(zeroreads, "still", lambda s, seconds=0.3: np.zeros(6))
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
    monkeypatch.setattr(zeroreads, "still", lambda s, seconds=0.3: np.zeros(6))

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
    """The refusal the file's zeros state gives (zerocheck.flags: the doubted reason and remedy), or None when trusted."""
    from host.calrun import zerocheck

    return zerocheck.flags(CalStore(cal_path).read().get("zeros"))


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
    assert session.machine.zeros_unverified == _file_zeros_pending(cal_file), (
        "the machine and the file disagree on the zeros check"
    )
    assert CalStore(cal_file).read().get("zeros") == pre_zeros, "the file's zeros marker was not restored"
    assert session.machine.hold_enable is None
