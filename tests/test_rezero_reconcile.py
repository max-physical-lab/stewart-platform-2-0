"""The calibration journal after a crash (host/calrun/reconcile.py reconcile, host/cal/calstore.py begin/commit/abort) and the hold on Enable. Pure: the
machine is a fake that reports a CRC and a read, and takes an ORIGIN or refuses it. The file is a real store file in tmp_path."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.cal import calib as C
from host.link import calmodel
from host.base.clock import Clock
from host.calrun import reconcile, rezero
from host.link import wire
from host.base.linkvocab import Status
from host.cal.calstore import CalStore
from host.rtclient.machine import RtMachine
from host.rtclient.env import Binary
from tests.calfixtures import seed_cal
from tests.doubtrecorder import DoubtRecorder
from tests.manualclock import ManualClock


BASE = calmodel.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)
NEW = calmodel.Calib(
    BASE.legmap, BASE.sign, (0, 1, -2, 3, 0, 6), (0.0, 0.0, 0.0, 0.0, 0.0, 0.01)
)  # leg 5: one turn more, a zero of 0.01
WANT = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.5])  # what leg 5 was asked to read
Q_OK = WANT - NEW.zero_error  # the G474's reads when the operation landed right
Q_BAD = Q_OK + np.array([0.0, 0.0, 0.0, 0.0, 0.0, 1.0])  # a leg a turn off
FLOOR0 = {
    5: 4
}  # leg 5 read whole turn 4 before the operation (the file says 5: the G474 may hold another frame than the file)


class Fake:
    """A machine as reconcile sees it (host/rtclient/machine.py): its newest STATUS (CRC, read), its link clock, and an ORIGIN it applies
    or refuses."""

    def __init__(self, cfg, q, origin_ok=True):
        self.msg = None if cfg is None else SimpleNamespace(cfg=cfg, qok=wire.QOK_ALL)
        self._q, self.origin_ok, self.calib, self.hold_enable, self.origins = (
            np.asarray(q, float),
            origin_ok,
            BASE,
            None,
            [],
        )
        self.zeros_unverified = None
        self.clock = Clock()  # (RtMachine.clock: every real link has one)

    def status(self):
        return SimpleNamespace(q=self._q, state="off")

    def adopt(self, calib):
        if self.msg is None or self.msg.cfg != calib.config().crc:
            return False
        self.calib = calib
        return True

    def origin(self, turns, origin=None):
        if not self.origin_ok:
            raise ValueError("origin refused")
        self.origins.append(dict(turns))
        self.calib = replace(self.calib, turns=tuple(turns.get(i, self.calib.turns[i]) for i in range(6)))


def _journal(tmp_path, op_id="abc", camera=False):
    """A file at rev 1 (BASE) with a pending rezero of leg 5 that a host died in the middle of."""
    path = tmp_path / "cal.json"
    seed_cal(BASE, path)
    store = CalStore(path, fullsync=False)
    store.begin(
        "rezero", "host:rezero", rezero.payload([5], {5: 6}, WANT, NEW, FLOOR0, camera), expect_rev=1, op_id=op_id
    )
    return path, store


def test_hold_enable_refuses_enable():
    m = RtMachine(
        "/dev/null", BASE, Binary("env", Path("sp2-daemon"), present=False)
    )  # (the refusal is before any I/O)
    m.hold_enable = "cal_pending: rezero abc outcome unknown (test)"
    with pytest.raises(ValueError, match=r"^enable: cal_pending"):
        m.power("enable")


def test_the_file_crc_means_the_origin_never_landed(tmp_path):
    path, store = _journal(tmp_path)
    m = Fake(BASE.config().crc, Q_OK)
    assert reconcile.reconcile(m, store, C.load(path)) == C.load(path)
    on_disk = store.read()
    assert "pending" not in on_disk and on_disk["last_abort"]["rolled_back"] is True and m.origins == []


def test_the_new_crc_with_the_wanted_reads_is_committed(tmp_path):
    path, store = _journal(tmp_path)
    calib = C.load(path)
    m = Fake(NEW.config().crc, Q_OK)
    out = reconcile.reconcile(m, store, calib)
    assert out.turns == NEW.turns and out.zero == NEW.zero and out.rev == 3 == store.rev()
    on_disk = store.read()
    assert on_disk["turns"] == list(NEW.turns) and on_disk["zero"] == list(NEW.zero) and "pending" not in on_disk
    assert m.calib == out and m.origins == []
    assert on_disk["zeros"]["state"] == "doubted"  # (an encoder re-zero's: a still must verify it)


def test_a_camera_operation_reconciles_trusted(tmp_path):
    """#1671: a camera ORIGIN the G474 took before the hub died reconciles trusted, as its own commit writes it: the journal carries
    `camera` and reconcile passes it to the store apply (without it, the same commit is doubted and costs a second still)."""
    path, store = _journal(tmp_path, camera=True)
    assert store.read()["pending"]["camera"] is True  # (journaled: reconcile reads it back)
    calib = C.load(path)
    m = Fake(NEW.config().crc, Q_OK)
    out = reconcile.reconcile(m, store, calib)
    on_disk = store.read()
    assert on_disk["zeros"] == {"state": "trusted", "source": "vision", "rev": on_disk["rev"]}
    assert m.zeros_unverified is None and out.turns == NEW.turns and out.zero == NEW.zero


def test_the_new_crc_with_wrong_reads_is_undone_on_the_g474(tmp_path):
    path, store = _journal(tmp_path)
    calib = C.load(path)
    m = Fake(NEW.config().crc, Q_BAD)
    out = reconcile.reconcile(m, store, calib)
    assert m.origins == [
        {5: 4}
    ]  # ORIGIN back to the whole turn the legs read before (the journal's floor0), not the file's turn
    assert (
        out == m.calib and out.turns == (0, 1, -2, 3, 0, 4) and out.zero == BASE.zero
    )  # (the one calibration: the G474's turns, the file's zero)
    on_disk = store.read()
    assert (
        "pending" not in on_disk
        and on_disk["turns"] == list(BASE.turns)
        and on_disk["last_abort"]["rolled_back"] is True
    )


class _UndoRecorder(DoubtRecorder):
    """The rtcore machine the undo runs on, with the link as the fake's: STATUS is `stub_q`, the newest one `stub_msg`.
    Its ORIGIN does not end the turns-proven state, so a proof is still standing when the undo's ORIGIN returns. In production
    origin ends it on entry and exit (`_turns_write`, host/rtclient/machine.py), and a still can set a proof after that exit. The
    write-back that follows (host/calrun/reconcile.py) is not under the bracket, so the end reconcile makes before it is what clears
    that proof; this fake keeps the proof standing, so the test reads that end's effect.
    `calib_states` (DoubtRecorder) is the state at each calibration written."""

    stub_msg: SimpleNamespace | None = None
    stub_q: np.ndarray
    origins: list[dict[int, int]]

    @property
    def msg(self) -> Any:
        return self.stub_msg

    def status(self) -> Status:
        return Status(np.zeros(wire.N), self.stub_q, state="off")

    def adopt(self, calib: calmodel.Calib) -> bool:
        return self.stub_msg is not None and self.stub_msg.cfg == calib.config().crc

    def origin(self, turns: dict[int, int], origin: dict[str, Any] | None = None) -> None:
        self.origins.append(dict(turns))
        self.calib = replace(self.calib, turns=tuple(turns.get(i, self.calib.turns[i]) for i in range(wire.N)))


def test_the_undo_ends_the_turns_proven_state_before_the_zero_write_back(tmp_path):
    """Mutant: the undo's end before the zero write-back is removed (host/calrun/reconcile.py). The write-back then sees the
    proof standing (calib_states [True, True]); the fake's ORIGIN keeps the proof, so only that end clears it."""
    path, store = _journal(tmp_path)
    m = _UndoRecorder("/dev/null", BASE, Binary("env", Path("sp2-daemon"), present=False), clock=ManualClock())
    m.calib_states = []
    m.turns_proven = True
    m.stub_msg, m.stub_q, m.origins = SimpleNamespace(cfg=NEW.config().crc, qok=wire.QOK_ALL), Q_BAD, []
    out = reconcile.reconcile(m, store, C.load(path))
    assert m.origins == [{5: 4}]
    assert m.calib_states == [
        True,
        False,
    ]  # ORIGIN wrote its turns with the proof standing; the write-back saw it ended
    assert m.turns_proven is False and out == m.calib


def test_a_failed_undo_holds_enable_and_keeps_the_pending(tmp_path):
    path, store = _journal(tmp_path)
    m = Fake(NEW.config().crc, Q_BAD, origin_ok=False)
    reconcile.reconcile(m, store, C.load(path))
    assert str(m.hold_enable).startswith("cal_pending: rezero abc outcome unknown")
    assert store.read()["pending"]["state"] == "unknown"  # kept: the next open settles it


def test_another_config_is_the_file_authoritative(tmp_path):
    path, store = _journal(tmp_path)
    reconcile.reconcile(Fake(0xDEADBEEF, Q_OK), store, C.load(path))
    on_disk = store.read()
    assert "pending" not in on_disk and on_disk["last_abort"]["rolled_back"] is False


def test_reconcile_waits_for_a_valid_status_then_holds(tmp_path):
    path, store = _journal(tmp_path)
    calib = C.load(path)
    m = Fake(None, Q_OK)  # no STATUS at all
    assert reconcile.reconcile(m, store, calib, wait=0.05) == calib
    assert str(m.hold_enable).startswith("cal_pending")
    assert store.read()["pending"]["id"] == "abc"


def test_a_second_round_updates_the_same_pending(tmp_path):
    path, store = _journal(tmp_path)
    doc = store.begin(
        "rezero", "host:rezero", rezero.payload([5], {5: 6}, WANT, NEW, FLOOR0), expect_rev=1, op_id="abc"
    )
    assert doc["pending"]["round"] == 2 and doc["pending"]["id"] == "abc"


def test_commit_clears_trim_pending_for_the_folded_legs(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(BASE, path)
    store = CalStore(path, fullsync=False)
    store.update(
        "host:trim",
        "trimmed beyond MAX_ZERO",
        lambda d: d.__setitem__("trim_pending", {"zero": [0.3] * 6, "legs": [0, 2], "at": "t", "base_rev": 1}),
    )
    rev = store.rev()
    store.begin("rezero", "host:rezero", {"legs": [0]}, expect_rev=rev, op_id="abc")
    assert store.commit("abc", "host:rezero", lambda d: None, "fold leg 0")["trim_pending"]["legs"] == [2]
    rev = store.rev()
    store.begin("rezero", "host:rezero", {"legs": [2]}, expect_rev=rev, op_id="def")
    assert "trim_pending" not in store.commit("def", "host:rezero", lambda d: None, "fold leg 2")
