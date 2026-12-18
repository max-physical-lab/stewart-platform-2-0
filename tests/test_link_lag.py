"""#1109 / #1115: the host read the G474 up to 17.5 s late (felix, 12-14), and every decision in that stretch was made on frames that old: a turn-jump
guard tripped on a planned move, and a `power stop` the G474 had processed was judged "never processed it (STATUS.ack 194)". The link measures how
late it reads (`LinkCore.lag`), calls a lagging read `blind` (no finding comes from it), throws the input away when the reader is not catching up
and loses the link when that does not help (host/link/lagwatch.py)."""

import os
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.link import linkio, wire
from host.link.calmodel import IDENTITY
from host.link.lagwatch import FLOOR, GIVE_UP, WINDOW, LagWatch, flush
from host.link.linkcore import LinkCore
from host.link.linkio import SerialTransport
from host.base.clock import Clock
from host.base.linkvocab import LinkError, Unanswered
from host.base.eventlog import EventLog
from host.machine.realmachine import RealMachine
from host.safety.accel import GuardTrip
from host.served.realrun import RealRunner
from tests.linkkit import StubPipe

STATUS_DT = 1 / 800  # s between the G474's STATUS


def _status(seq: int, g: float, ack: int = 0, q0: float = 0.0) -> wire.StatusMsg:
    q = np.zeros(wire.N)
    q[0] = q0
    st = wire.Status(np.full(wire.N, g), q, "on", ("on",) * wire.N, None, False, g, 0.0)
    return wire.StatusMsg(seq, st, cfg=IDENTITY.config().crc, ack=ack)


class World:
    """A link on a clock the test moves, and the STATUS the G474 would have sent by the time `t`."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.clock = Clock(mono=lambda: self.t)
        self.link = LinkCore(cast(Any, lambda: None), IDENTITY, self.clock, EventLog(clock=self.clock), 0.05)
        self.link.up = (
            True  # (past the handshake: the lag is measured by the checks a connected link runs on each STATUS)
        )
        self.seq = 0

    def hear(self, g: float, ack: int = 0, q0: float = 0.0) -> None:
        """The host reads the STATUS the G474 stamped `g` now (the clock the link measures lag against moved to `t`)."""
        self.seq += 1
        self.link.on_frame(_status(self.seq, g, ack, q0), self.clock.now())


def _steady(w: World, seconds: float, ack: int = 0) -> float:
    """The host reads each STATUS as it is sent (a pipe 10 ms long): returns the G474 time after them."""
    g = 0.0
    for _ in range(int(seconds / STATUS_DT)):
        g += STATUS_DT
        w.t = 1000.0 + g + 0.010
        w.hear(g, ack)
    return g


def test_lag_is_how_late_the_newest_status_was_read():
    w = World()
    g = _steady(w, 0.5)
    assert w.link.lag < 1e-3 and not w.link.blind
    w.t += 0.4  # the host did not read for 0.4 s: the next STATUS in the pipe is the one the G474 sent 0.4 s ago
    w.hear(g + STATUS_DT)
    assert w.link.lag == pytest.approx(0.4, abs=0.01) and w.link.blind


@pytest.mark.parametrize(("lag", "held"), [(0.4, 0.0), (0.07, 0.04)])
def test_receiving_an_old_status_does_not_allow_a_target(lag, held):
    w = World()
    pipe = StubPipe()
    machine = RealMachine(lambda: pipe, IDENTITY, clock=w.clock, link_timeout=0.5)
    w.link = machine.link
    w.link.tp = pipe
    w.link.mark_up()
    g = _steady(w, 0.5)
    machine.send(np.zeros(wire.N))
    assert [type(m) for m in pipe.sent()] == [wire.Target]

    w.t += STATUS_DT + lag
    w.hear(g + STATUS_DT)
    assert w.link.rx == w.clock.now() and w.link.lag == pytest.approx(lag, abs=0.001)
    w.t += held
    machine.send(np.zeros(wire.N))
    assert [type(m) for m in pipe.sent()] == [wire.Target], "the newly received but old STATUS allowed another TARGET"
    runner = RealRunner(cast(Any, None), machine, w.clock)
    with pytest.raises(GuardTrip, match="reads are too old"):
        runner.tick(w.clock.now())  # the stale read is rejected before a mode computes its next target


def test_a_late_read_is_not_a_finding_that_the_g474_never_processed_a_command():
    """#1109: the STATUS the host had said ack 194, 13 s old; the G474 had processed 195 and 196."""
    w = World()
    g = _steady(w, 0.5, ack=194)
    assert "never processed" in w.link.ack_note(195)  # a current STATUS still says it
    w.t += 13.0
    w.hear(g + STATUS_DT, ack=194)
    note = w.link.ack_note(195)
    assert "never processed" not in note and note.startswith("unknown") and "13" in note


def test_the_lag_watch_leaves_a_stall_that_clears_alone():
    lw = LagWatch()
    assert lw.note(0.0, 0.0) == ""
    assert lw.note(WINDOW, 0.6) == ""  # a 0.6 s stall: above the floor now, but it was nothing a window ago
    assert lw.note(2 * WINDOW, 0.05) == ""  # and cleared


def test_the_lag_watch_flushes_a_lag_that_does_not_fall_and_gives_up_after_a_few_windows():
    lw = LagWatch()
    lag, now = FLOOR + 0.2, 0.0
    answers = []
    for _ in range(GIVE_UP + 2):
        answers.append(lw.note(now, lag))
        now += WINDOW
        lag += 0.55 * WINDOW  # the lag of 12-14: +0.55 s per s
    assert answers[:2] == ["", "flush"] and answers.count("flush") == GIVE_UP - 1 and answers[GIVE_UP] == "give_up"
    lw.reset()
    assert lw.note(now, lag) == ""


class Pipe:
    """A transport whose reader is slower than the G474: it hands over `rate` s of the G474's time per s of link time."""

    def __init__(self, w: World, rate: float, flushable: bool) -> None:
        self.w, self.rate, self.g, self.sent, self.flushes = w, rate, 0.0, 0.0, 0
        self.fed = 0.0  # G474 time delivered so far
        if flushable:
            self.flush_input = self._flush

    def _flush(self) -> None:
        self.flushes += 1
        self.fed = self.w.t - 1000.0  # the next byte is the live one

    def read(self, timeout: float) -> bytes:
        if timeout == 0.0:
            return b""  # (the pump's second read: the pipe is empty)
        step = 0.02 * self.rate
        out = b""
        n = max(1, int(step / STATUS_DT))
        for _ in range(n):
            self.fed += STATUS_DT
            self.w.seq += 1
            out += wire.encode(_status(self.w.seq, self.fed))
        return out

    def write(self, data: bytes) -> None: ...

    def close(self) -> None: ...


def _run(w: World, tp: Pipe, seconds: float) -> list[float]:
    w.link.tp = cast(Any, tp)
    lags = []
    for _ in range(int(seconds / 0.02)):
        w.t += 0.02
        w.link.pump(0.02)
        lags.append(w.link.lag)
    return lags


def test_a_reader_that_is_not_catching_up_flushes_its_input_and_the_lag_stays_bounded():
    w = World()
    tp = Pipe(w, rate=0.45, flushable=True)  # 0.45 s of G474 per s: the lag grows 0.55 s per s (felix 12-14)
    lags = _run(w, tp, 10.0)
    assert tp.flushes >= 1 and w.link.stats["lag_flushes"] == tp.flushes
    assert max(lags) < 2.0, max(lags)  # (unflushed it is 5.5 s at 10 s)
    assert w.link.trouble is None


def test_a_flush_that_does_not_help_loses_the_link_so_a_reconnect_empties_the_pipe():
    w = World()
    tp = Pipe(w, rate=0.45, flushable=False)
    _run(w, tp, 6.0)
    assert w.link.trouble and "late" in w.link.trouble


class _Port:
    """A pyserial stand-in: reads hand over what was queued, `in_waiting` is the next piece's size."""

    def __init__(self, pieces: list[bytes]) -> None:
        self.pieces = list(pieces)
        self.r, w = os.pipe()
        os.write(w, b"x")
        self.w = w

    def fileno(self) -> int:
        return self.r

    @property
    def in_waiting(self) -> int:
        return len(self.pieces[0]) if self.pieces else 0

    def read(self, n: int = 1) -> bytes:
        return self.pieces.pop(0) if self.pieces else b""

    def close(self) -> None:
        os.close(self.r)
        os.close(self.w)


def test_a_read_off_a_full_buffer_does_not_sleep_for_the_rest_of_the_frame(monkeypatch):
    """#1115: every read of the 40 s the host fell behind was a full 2040 B, cut mid-frame, and each went to sleep for the rest of the frame: a
    scheduler round trip (15-30 ms on a loaded felix) per read, which is less than the G474 sends."""
    port = _Port([b"\x01" * 2040, b"\x01" * 2040])
    monkeypatch.setattr(linkio.time, "sleep", lambda s: pytest.fail("slept on a full read"))
    tp = SerialTransport.over(port, "dev")
    try:
        assert len(tp.read(0.0)) == 2040
    finally:
        port.close()


def test_a_read_that_ends_mid_frame_with_nothing_more_waiting_still_gathers_the_rest(monkeypatch):
    """#634 stays: a STATUS is four 64-byte packets 0.12 ms apart; the short wait takes the frame whole instead of waking the pump for each."""
    port = _Port([b"\x01" * 100, b"\x02" * 50 + b"\x00"])
    slept = []
    monkeypatch.setattr(linkio.time, "sleep", lambda s: slept.append(s))
    tp = SerialTransport.over(port, "dev")
    try:
        data = tp.read(0.0)
    finally:
        port.close()
    assert slept == [linkio.GATHER_S] and len(data) == 151 and data[-1] == 0


def test_flush_input_goes_to_the_port():
    calls = []
    port = SimpleNamespace(reset_input_buffer=lambda: calls.append(1))
    SerialTransport.over(port, "dev").flush_input()
    assert calls == [1]
    gone = SerialTransport.over(
        SimpleNamespace(reset_input_buffer=lambda: (_ for _ in ()).throw(OSError("gone"))), "dev"
    )
    assert (
        flush(gone) is False and flush(SerialTransport.over(port, "dev")) is True
    )  # (a pipe has no OS buffer: nothing to flush)
    assert flush(object()) is False


def _blind_machine(blind: bool):
    log = []
    link = SimpleNamespace(
        lost=None,
        blind=blind,
        lag=13.0,
        log=SimpleNamespace(add=lambda kind, **kw: log.append((kind, kw.get("blind")))),
        _next=lambda: 7,
        _mark_waiting=lambda s: None,
        set_enable_pending=lambda s: None,
        write=lambda *a, **k: None,
        _await_reply=lambda s: (_ for _ in ()).throw(LinkError("no reply to command 7")),
        ack_note=lambda s: "note",
    )
    lost = []
    m = SimpleNamespace(
        link=link, supervisor=SimpleNamespace(lose=lambda why, **kw: lost.append(why)), silent_reboots=0
    )
    return m, log, lost


@pytest.mark.parametrize("action", ["stop", "disable"])
def test_a_command_unanswered_while_the_host_reads_late_does_not_lose_the_link(action):
    m, log, lost = _blind_machine(True)
    with pytest.raises(Unanswered):
        RealMachine.write_power(cast(Any, m), action)
    assert lost == [] and ("no_reply", True) in log


def test_the_same_silence_on_a_current_link_still_loses_it():
    m, log, lost = _blind_machine(False)
    with pytest.raises(Unanswered):
        RealMachine.write_power(cast(Any, m), "stop")
    assert len(lost) == 1 and ("no_reply", False) in log


def test_an_unanswered_enable_loses_the_link_even_when_blind():
    """(It may have been enabling: the loss stops the machine, whatever the late STATUS says.)"""
    m, log, lost = _blind_machine(True)
    with pytest.raises(Unanswered):
        RealMachine.write_power(cast(Any, m), "enable")
    assert len(lost) == 1
