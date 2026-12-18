"""#904: the link log keeps the whole fault text. The G474 says a fault in one STATUS and appends the drives' own readings (leg n: 0x35 crank ..,
0x39 error .., the 'same bytes' count of #341) a few ms later with the state unchanged; the log wrote the text only when the state changed, so the
diagnosis never reached link-*.jsonl or fault_snapshot. A changed text under the same state is a `fault_text` row, a bounded number of them."""

from __future__ import annotations

import numpy as np

from host.link import faulttext, wire
from host.link.calmodel import IDENTITY
from host.link.linkcore import LinkCore
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from tests.linkkit import StubPipe

FOLLOW = "leg 2: drive does not follow F5 (reads within 0.00 deg for 500 ms, target moved 1.20 deg, the last 41 replies carried the same bytes)"
DIAG = FOLLOW + "; leg 2: 0x35 crank -5.95 deg, read -4.35, 0x39 error 0.02"


def _core() -> tuple[LinkCore, EventLog]:
    clock = Clock()
    log = EventLog(clock=clock)
    core = LinkCore(connect=lambda: StubPipe(), calib=IDENTITY, clock=clock, log=log, link_timeout=0.5)
    return core, log


def _status(seq: int, state: str, fault: str | None) -> wire.StatusMsg:
    st = Status(np.zeros(wire.N), np.zeros(wire.N), state, ("on",) * wire.N, fault)
    return wire.StatusMsg(seq, st, 0xF00D, IDENTITY.config().crc)


def _rows(log: EventLog, kind: str) -> list[dict]:
    return [e for e in log.ring if e["kind"] == kind]


def test_the_diagnosis_appended_after_a_fault_reaches_the_log() -> None:
    core, log = _core()
    core.on_frame(_status(1, "on", None), 0.0)
    core.on_frame(_status(2, "fault", FOLLOW), 0.001)
    core.on_frame(_status(3, "fault", FOLLOW), 0.002)  # the same text again: nothing new
    core.on_frame(_status(4, "fault", DIAG), 0.005)  # the drives' readings, a few ms later, the state the same
    assert [e["fault"] for e in _rows(log, "state")][-1] == FOLLOW
    assert [e["fault"] for e in _rows(log, "fault_text")] == [DIAG]


def test_a_text_the_g474_keeps_rewriting_is_bounded() -> None:
    core, log = _core()
    core.on_frame(_status(1, "fault", FOLLOW), 0.0)
    for i in range(faulttext.FAULT_TEXT_ROWS * 3):
        core.on_frame(_status(i + 2, "fault", f"{FOLLOW}; {i}"), 0.001 * (i + 1))
    assert len(_rows(log, "fault_text")) == faulttext.FAULT_TEXT_ROWS
    core.on_frame(_status(500, "off", None), 1.0)  # the state changes: the next fault has its rows again
    core.on_frame(_status(501, "fault", "leg 1: another"), 1.001)
    core.on_frame(_status(502, "fault", "leg 1: another, more"), 1.002)
    assert [e["fault"] for e in _rows(log, "fault_text")][-1] == "leg 1: another, more"


def test_no_text_no_row() -> None:
    core, log = _core()
    for i in range(5):
        core.on_frame(_status(i, "on", None), 0.001 * i)
    assert _rows(log, "fault_text") == []
