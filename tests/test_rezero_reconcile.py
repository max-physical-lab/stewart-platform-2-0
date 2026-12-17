"""The calibration journal after a crash (host/calrun/reconcile.py reconcile, host/cal/calstore.py begin/commit/abort) and the hold on Enable. Pure: the
machine is a fake that reports a CRC and a read, and takes an ORIGIN or refuses it. The file is a real store file in tmp_path."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.cal import calib as C
from host.link import calmodel
from host.base.clock import Clock
from host.calrun import reconcile, rezero
from host.link import wire
from host.cal.calstore import CalStore
from host.machine.realmachine import RealMachine
from tests.calfixtures import seed_cal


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
    """A machine as reconcile sees it (host/machine/realmachine.py): its newest STATUS (CRC, read), its link clock, and an ORIGIN it applies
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
        self.clock = Clock()  # (RealMachine.clock: every real link has one)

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


def _journal(tmp_path, op_id="abc"):
    """A file at rev 1 (BASE) with a pending rezero of leg 5 that a host died in the middle of."""
    path = tmp_path / "cal.json"
    seed_cal(BASE, path)
    store = CalStore(path, fullsync=False)
    store.begin("rezero", "host:rezero", rezero._payload([5], {5: 6}, WANT, NEW, FLOOR0), expect_rev=1, op_id=op_id)
    return path, store


def test_hold_enable_refuses_enable():
    m = RealMachine(lambda: pytest.fail("no link is opened"), BASE)  # (the refusal is before any I/O)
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


class ProofFake(Fake):
    """A machine a camera still can prove the turns on: its ORIGIN lets a still finish during the RPC, so the turns it writes carry a proof (the
    still reads the epoch after the end before the RPC). `calib_states` is the turns-proven state at each calibration written (host/rules/zeros.py)."""

    admits_turns_proven: bool = True
    turns_proven: bool = False
    turns_epoch: int = 0

    def __init__(self, cfg: int | None, q: np.ndarray) -> None:
        self.calib_states: list[bool] = []
        super().__init__(cfg, q)

    @property
    def calib(self) -> calmodel.Calib:
        return self.calib_now

    @calib.setter
    def calib(self, value: calmodel.Calib) -> None:
        self.calib_states.append(self.turns_proven)
        self.calib_now = value

    def end_turns_proven(self) -> None:
        self.turns_epoch += 1
        self.turns_proven = False

    def prove_turns(self, proven: bool, epoch: int) -> None:
        if self.turns_epoch == epoch:
            self.turns_proven = proven

    def origin(self, turns: dict[int, int], origin: dict[str, Any] | None = None) -> None:
        self.prove_turns(True, self.turns_epoch)  # a still finishes during the RPC
        super().origin(turns, origin)


def test_the_undo_ends_the_turns_proven_state_before_it_writes_the_zero_back(tmp_path):
    """Mutant: the undo's end before the zero write-back is removed (reconcile.py). ORIGIN's end is around its RPC, and a still can prove the
    turns during the undo, so the write-back ends the state itself and does not rely on origin's end (review item 5 of the C(2) change)."""
    path, store = _journal(tmp_path)
    m = ProofFake(NEW.config().crc, Q_BAD)
    out = reconcile.reconcile(m, store, C.load(path))
    assert m.origins == [{5: 4}]
    assert m.calib_states[-2:] == [True, False]  # the turns written with the proof standing; the zero written back with the state ended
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
        "rezero", "host:rezero", rezero._payload([5], {5: 6}, WANT, NEW, FLOOR0), expect_rev=1, op_id="abc"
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
