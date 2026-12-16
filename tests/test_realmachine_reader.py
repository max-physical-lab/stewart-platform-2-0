"""RealMachine's reader thread under the thread guard (host/machine/realmachine.py): its death, of any kind, is declared as the link's loss
and `reader_failed` says why, which the host's tick ends the session on (host/served/realrun.py)."""

import threading
from typing import Any, cast

from host.link.calmodel import IDENTITY
from host.machine.realmachine import RealMachine


class Boom(BaseException):
    pass


def test_a_reader_that_dies_of_a_base_exception_is_declared_lost_and_reader_failed_says_why(monkeypatch):
    monkeypatch.setattr(
        threading, "excepthook", lambda args: None
    )  # (the guard re-raises: the thread's hook would print it)
    m = RealMachine(cast(Any, lambda: None), IDENTITY)  # (no pipe is ever opened: _connect is stubbed)
    monkeypatch.setattr(m.supervisor, "_connect", lambda: None)  # (no pipe: the open is the thread's start only)

    def reader_breaks():
        raise Boom("reader gone")

    monkeypatch.setattr(m.supervisor, "run", reader_breaks)
    m.open()
    assert m.thread is not None
    m.thread.join(2.0)
    assert not m.thread.is_alive()
    assert m.reader_failed == "the link reader thread died: Boom: reader gone"
    assert m.lost is not None and "reader gone" in m.lost
    # no pipe was ever opened: the reason is the one `lost` event (was None); no stop, no fault snapshot, and no loss counted
    kinds = [ev["kind"] for ev in m.link.log.ring]
    assert "stop" not in kinds and "stop_failed" not in kinds, kinds
    assert "fault_snapshot" not in kinds and "fault_snapshot_skipped" not in kinds, kinds
    lost = [ev for ev in m.link.log.ring if ev["kind"] == "lost"]
    assert len(lost) == 1 and lost[0]["was"] is None and "reader gone" in lost[0]["why"], lost
    assert m.link.stats["losses"] == 0
