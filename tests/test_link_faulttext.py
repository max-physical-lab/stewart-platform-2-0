"""#904: the link log keeps the whole fault text. The G474 says a fault in one STATUS and appends the drives' own readings (leg n: 0x35 crank ..,
0x39 error .., the 'same bytes' count of #341) a few ms later with the state unchanged; the log wrote the text only when the state changed, so the
diagnosis never reached link-*.jsonl or fault_snapshot. A changed text under the same state is a `fault_text` row, a bounded number of them.

Drives host/link/faulttext.py FaultText directly (the module the log uses, which survives the cut); the STATUS feed is the one the link's
reader gives it: each STATUS's state and its fault text, judged against the last one's."""

from __future__ import annotations

import numpy as np

from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.link import faulttext, wire
from host.link.calmodel import IDENTITY

FOLLOW = "leg 2: drive does not follow F5 (reads within 0.00 deg for 500 ms, target moved 1.20 deg, the last 41 replies carried the same bytes)"
DIAG = FOLLOW + "; leg 2: 0x35 crank -5.95 deg, read -4.35, 0x39 error 0.02"


class _Watch:
    """The snapshot seam of the link's watch (a fault takes its snapshot); not under test here."""

    def snapshot(self, *_a, **_kw) -> None:
        pass


def _feed(msgs) -> EventLog:
    """Each STATUS through FaultText.log the way the link's reader calls it: the last state and the text the last STATUS had."""
    log = EventLog(clock=Clock())
    ft, watch = faulttext.FaultText(), _Watch()
    old_state = None
    for m in msgs:
        old_fault = ft.seen(m.status.fault)
        ft.log(m, old_state, old_fault, log, watch)
        old_state = m.status.state
    return log


def _status(seq: int, state: str, fault: str | None) -> wire.StatusMsg:
    st = Status(np.zeros(wire.N), np.zeros(wire.N), state, ("on",) * wire.N, fault)
    return wire.StatusMsg(seq, st, 0xF00D, IDENTITY.config().crc)


def _rows(log: EventLog, kind: str) -> list[dict]:
    return [e for e in log.ring if e["kind"] == kind]


def test_the_diagnosis_appended_after_a_fault_reaches_the_log() -> None:
    log = _feed(
        [
            _status(1, "on", None),
            _status(2, "fault", FOLLOW),
            _status(3, "fault", FOLLOW),  # the same text again: nothing new
            _status(4, "fault", DIAG),  # the drives' readings, a few ms later, the state the same
        ]
    )
    assert [e["fault"] for e in _rows(log, "state")][-1] == FOLLOW
    assert [e["fault"] for e in _rows(log, "fault_text")] == [DIAG]


def test_a_text_the_g474_keeps_rewriting_is_bounded() -> None:
    msgs = [_status(1, "fault", FOLLOW)]
    msgs += [_status(i + 2, "fault", f"{FOLLOW}; {i}") for i in range(faulttext.FAULT_TEXT_ROWS * 3)]
    msgs += [
        _status(500, "off", None),
        _status(501, "fault", "leg 1: another"),
        _status(502, "fault", "leg 1: another, more"),
    ]
    log = _feed(msgs)
    assert (
        len(_rows(log, "fault_text")) == faulttext.FAULT_TEXT_ROWS + 1
    )  # the bound per state, then one more after the state changed
    assert [e["fault"] for e in _rows(log, "fault_text")][-1] == "leg 1: another, more"


def test_no_text_no_row() -> None:
    log = _feed([_status(i, "on", None) for i in range(5)])
    assert _rows(log, "fault_text") == []
