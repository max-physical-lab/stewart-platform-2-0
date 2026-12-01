"""X43 (critical for P1.10): the real port's write budget is derived from the firmware's silence budget, not from typical CDC latency, and a stall the
budget rides out is counted (write_stall_n, write_stall_max_ms), never a fault. A write that cannot finish inside the budget is a dead link.
Pure: a stub pipe whose write takes a set time (tests/linkkit.py)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from host.link import wire
from host.link.calmodel import IDENTITY
from host.link.linkcore import LinkCore
from host.link.linkio import REAL_WRITE_TIMEOUT, WRITE_STALL_S, WRITE_TIMEOUT, Clock, EventLog, LinkClosed
from tests.linkkit import StubPipe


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
    assert WRITE_TIMEOUT < REAL_WRITE_TIMEOUT < 0.250 - 0.0748  # more than the 5 ms of the old value, and well inside the silence budget


def test_the_old_constant_keeps_its_meaning_for_everything_else():
    assert WRITE_TIMEOUT == 0.005  # the emulator's pty and the others: unchanged (X43 scope: the real port only)
    assert WRITE_STALL_S == WRITE_TIMEOUT  # a stall is anything past the old constant: counted, not a fault


def test_a_10_ms_stall_on_the_real_port_is_counted_and_is_not_a_fault():
    pipe = StubPipe(write_delay=0.010)  # the write takes 10 ms and goes
    core = _core(pipe)
    core._write(wire.Target(1.0, np.zeros(6)))  # no raise: not a dead link
    assert len(pipe.written) == 1
    assert core.stats["write_stall_n"] == 1
    assert 9.0 <= core.stats["write_stall_max_ms"] < 80.0
    assert "write_stall" in _kinds(core)  # and in the link log


def test_a_stall_past_the_budget_is_a_dead_link():
    pipe = StubPipe(write_delay=0.100, fail_writes=True)  # the write cannot finish inside the budget: the port raises
    core = _core(pipe)
    with pytest.raises(LinkClosed):
        core._write(wire.Target(1.0, np.zeros(6)))
    assert core.stats["write_stall_n"] == 0 and "write_stall" not in _kinds(core)  # a write that failed is a fault, not a counted stall


def test_a_write_under_the_old_five_ms_is_not_counted():
    pipe = StubPipe()
    core = _core(pipe)
    core._write(wire.Target(1.0, np.zeros(6)))
    assert core.stats["write_stall_n"] == 0 and core.stats["write_stall_max_ms"] == 0.0


def test_the_real_port_uses_the_real_budget_and_the_emulator_its_own():
    import inspect

    from host.session import machsel

    src = inspect.getsource(machsel)
    assert 'REAL_WRITE_TIMEOUT if spec.kind == "real" else EMU_WRITE_TIMEOUT' in src
    assert "machine.lock_wait = EMU_LOCK_WAIT" in src


def test_the_real_port_raises_a_dead_link_when_pyserial_times_out_past_the_budget():
    """The real port: pyserial raises its timeout when a write cannot finish inside write_timeout (the budget): LinkClosed, a fault."""
    import time

    import serial

    from host.link.linkio import SerialTransport

    class TimingOut:
        def write(self, data):
            time.sleep(0.02)
            raise serial.SerialTimeoutException("write timeout")

    tp: Any = SerialTransport.__new__(SerialTransport)  # no device: the port is the stub
    tp._serial, tp.port, tp.device, tp._wrote = serial, TimingOut(), "/dev/stub", time.monotonic()
    with pytest.raises(LinkClosed):
        tp.write(b"\x00")
