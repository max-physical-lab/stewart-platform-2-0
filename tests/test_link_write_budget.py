"""X43 (critical for P1.10): the real port's write budget is derived from the firmware's silence budget, not from typical CDC latency, and a stall the
budget rides out is counted (write_stall_n, write_stall_max_ms), never a fault. A write that cannot finish inside the budget is a dead link.
Pure: a stub pipe whose write takes a set time (tests/linkkit.py)."""

from __future__ import annotations

import math
import threading
import time

import numpy as np
import pytest

from host.link import wire
from host.link.calmodel import IDENTITY
from host.link.linkcore import LinkCore
from host.base.fdwrite import WRITE_TIMEOUT
from host.base.linkvocab import LinkClosed
from host.link.linkio import REAL_WRITE_TIMEOUT, WRITE_STALL_S
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.machine.realmachine import RealMachine
from tests.linkkit import IDENTITY_CRC, StubPipe


def _core(pipe: StubPipe) -> LinkCore:
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    return core


def _kinds(core: LinkCore) -> list[str]:
    return [e["kind"] for e in core.log.ring]


def test_the_real_budget_is_derived_from_the_firmware_silence_and_the_worst_gap():
    """R38: the G474 holds safe after 250 ms of host silence. The budget is half of what the worst loop gap (74.8 ms) leaves of it, down to 10 ms."""
    assert REAL_WRITE_TIMEOUT == pytest.approx(0.08)
    assert REAL_WRITE_TIMEOUT == math.floor((0.250 - 0.0748) / 2 * 100) / 100
    assert (
        WRITE_TIMEOUT < REAL_WRITE_TIMEOUT < 0.250 - 0.0748
    )  # more than the 5 ms of the old value, and well inside the silence budget


def test_the_old_constant_keeps_its_meaning_for_everything_else():
    assert WRITE_TIMEOUT == 0.005  # the emulator's pty and the others: unchanged (X43 scope: the real port only)
    assert WRITE_STALL_S == WRITE_TIMEOUT  # a stall is anything past the old constant: counted, not a fault


def test_a_10_ms_stall_on_the_real_port_is_counted_and_is_not_a_fault():
    pipe = StubPipe(write_delay=0.010)  # the write takes 10 ms and goes
    core = _core(pipe)
    t0 = time.monotonic()
    core.write(wire.Target(1.0, np.zeros(6)))  # no raise: not a dead link
    wall_ms = (time.monotonic() - t0) * 1e3
    assert len(pipe.written) == 1
    assert core.stats["write_stall_n"] == 1
    # the stall it recorded is the write's own: at least the pipe's 10 ms, at most the wall time the test measured around the call (a loaded
    # computer stretched it to 189 ms against a fixed 80 ms bound, #378; the wall time stretches with it)
    assert 9.0 <= core.stats["write_stall_max_ms"] <= wall_ms + 1.0, (core.stats["write_stall_max_ms"], wall_ms)
    assert "write_stall" in _kinds(core)  # and in the link log


def test_a_stall_past_the_budget_is_a_dead_link():
    pipe = StubPipe(write_delay=0.100, fail_writes=True)  # the write cannot finish inside the budget: the port raises
    core = _core(pipe)
    with pytest.raises(LinkClosed):
        core.write(wire.Target(1.0, np.zeros(6)))
    assert core.stats["write_stall_n"] == 0 and "write_stall" not in _kinds(
        core
    )  # a write that failed is a fault, not a counted stall


def test_a_write_under_the_old_five_ms_is_not_counted():
    pipe = StubPipe()
    core = _core(pipe)
    core.write(wire.Target(1.0, np.zeros(6)))
    assert core.stats["write_stall_n"] == 0 and core.stats["write_stall_max_ms"] == 0.0


def test_the_real_port_uses_the_real_budget_and_the_emulator_its_own():
    import inspect

    from host.session import machsel

    src = inspect.getsource(machsel)
    assert 'REAL_WRITE_TIMEOUT if spec.kind == "real" else EMU_WRITE_TIMEOUT' in src
    assert "machine.lock_wait = EMU_LOCK_WAIT" in src


def test_a_write_that_went_out_is_no_timeout_when_its_thread_gets_back_late(monkeypatch):
    """#342: the bytes all went, and the writing thread got back from os.write past the budget (the process was not run: 158 ms on felix,
    inside the G474's 250 ms silence budget). Not a dead link. pyserial's own write calls that a timeout (it checks its deadline after a
    write that went out), which is why the real port does not write through it."""
    import os
    import tty

    import serial

    from host.link.linkio import SerialTransport

    master, slave = os.openpty()
    tty.setraw(slave)
    tp = SerialTransport(os.ttyname(slave), write_timeout=REAL_WRITE_TIMEOUT)
    real_write = os.write

    def late(fd, data):
        n = real_write(fd, data)
        if fd == tp.port.fd:
            time.sleep(1.5 * REAL_WRITE_TIMEOUT)  # back from the write after the deadline
        return n

    try:
        monkeypatch.setattr(os, "write", late)
        tp.write(b"abc")  # no LinkClosed
        assert os.read(master, 16) == b"abc"
        tp.port.write_timeout = REAL_WRITE_TIMEOUT
        with pytest.raises(serial.SerialTimeoutException):  # the control: pyserial's write, the same late return
            tp.port.write(b"def")
        assert os.read(master, 16) == b"def"  # (and the bytes had gone)
    finally:
        monkeypatch.undo()
        tp.close()
        for fd in (master, slave):
            os.close(fd)


def _live(pipe: StubPipe) -> RealMachine:
    """A real-port machine with a STATUS read just now and its config held: send() reaches the write."""
    clock = Clock()
    m = RealMachine(lambda: pipe, IDENTITY, clock, EventLog(clock=clock), link_timeout=0.5)
    m.link.tp = pipe
    m.link.mark_up()
    now = clock.now()
    st = Status(np.full(6, now), np.zeros(6), "off", ("off",) * 6, None, False, now, math.nan)
    m.link.msg = wire.StatusMsg(1, st, 0xF00D, IDENTITY_CRC, 0, 0, wire.QOK_ALL)
    m.link.rx = now
    return m


def _hold(lock: threading.Lock, held_s: float) -> threading.Thread:
    """Another thread takes `lock` and keeps it `held_s` s (a write in progress); returns once it holds it."""
    acquired = threading.Event()

    def run() -> None:
        with lock:
            acquired.set()
            time.sleep(held_s)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert acquired.wait(1.0)
    return t


def test_a_write_waiting_out_a_holder_inside_the_real_budget_is_sent_and_declares_no_loss():
    """The real port's lock wait covers its write budget: a holder that keeps the pipe 60 ms (past the old 50 ms wait, inside the 80 ms budget)
    delays the next TARGET, which is still sent, and the link is not declared lost."""
    assert 0.050 < 0.060 < REAL_WRITE_TIMEOUT
    pipe = StubPipe()
    m = _live(pipe)
    assert m.lock_wait >= REAL_WRITE_TIMEOUT
    holder = _hold(m.link.wlock, 0.060)
    m.send(np.zeros(6), m.clock.now())
    holder.join()
    assert len(pipe.written) == 1
    assert m.lost is None and m.link.stats["losses"] == 0
    assert "lost" not in [e["kind"] for e in m.log.ring]


def test_a_lock_wait_that_times_out_drops_the_target_and_is_not_a_lost_link():
    """A holder past the whole budget: the TARGET is not sent (counted as dropped) and nothing is declared lost. The holder's own failing
    write is what declares a loss; contention alone is not."""
    pipe = StubPipe()
    m = _live(pipe)
    holder = _hold(m.link.wlock, 0.300)
    m.send(np.zeros(6), m.clock.now())
    holder.join()
    assert pipe.written == []
    assert m.link.stats["dropped"] == 1
    assert m.lost is None and m.link.stats["losses"] == 0


def test_a_stop_that_cannot_get_the_line_is_a_loss_not_a_refusal():
    """The operator's Stop on a live link, with the write lock held past its wait: it is never just refused. The link is declared
    lost and its pipe let go, so no TARGET follows and the G474 holds by itself after 250 ms of silence."""
    from host.base.clock import Clock
    from host.base.linkvocab import LinkError
    from host.base.eventlog import EventLog
    from host.machine.realmachine import RealMachine
    from tests.linkkit import StubPipe

    pipe, clock = StubPipe(), Clock()
    m = RealMachine(lambda: pipe, IDENTITY, clock, EventLog(clock=clock), 0.5)
    m.link.tp, m.link.lost = pipe, None
    held, release = threading.Event(), threading.Event()

    def stalled_write():
        with m.link.wlock:
            held.set()
            release.wait(5)

    t = threading.Thread(target=stalled_write, daemon=True)
    t.start()
    held.wait(5)
    try:
        with pytest.raises(LinkError, match="link lost"):
            m.power("stop")
        assert m.link.lost is not None
        assert m.link.tp is None
    finally:
        release.set()
        t.join(5)
