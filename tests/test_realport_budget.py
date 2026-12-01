"""(1) A real CDC write that stalls 5-8 ms (the write losses seen on the bench: the G474 accepted the bytes 5-8 ms late) is not a dead
link: the real port's budget rides it out. (2) The run statistics are computed in a worker process, not a thread of the daemon, and the
worker's answer is the in-process fit (the statistics worker was removed with the legs package in 3417ee79)."""

from __future__ import annotations

import time

import numpy as np
import pytest

from host.session import machsel
from host.link.calmodel import IDENTITY
from host.link import linkio


class StallPort:
    """A pyserial port: a write that the OS takes `stall` seconds late, and pyserial's own timeout (raises past `write_timeout`).
    `written` holds the bytes that went out."""

    def __init__(self, stall: float, write_timeout: float):
        self.stall, self.write_timeout = stall, write_timeout
        self.written: list[bytes] = []

    def write(self, data: bytes) -> int:
        time.sleep(self.stall)
        if self.stall > self.write_timeout:
            raise TimeoutError("write timeout")
        self.written.append(bytes(data))
        return len(data)


def _transport(stall: float, budget: float) -> linkio.SerialTransport:
    tp: linkio.SerialTransport = linkio.SerialTransport.__new__(linkio.SerialTransport)
    tp._serial = type("S", (), {"SerialException": OSError})  # pyright: ignore[reportAttributeAccessIssue] — test stub for the pyserial module
    tp.port, tp.device, tp._wrote = StallPort(stall, budget), "/dev/stub", time.monotonic()  # pyright: ignore[reportAttributeAccessIssue] — a stalling stub stands in for serial.Serial
    return tp


class _RecordingSerial:
    def __init__(self, device, write_timeout=None):
        self.device, self.write_timeout = device, write_timeout


class _OpenOnly:
    """Stands in for RealMachine: `open` builds the transport the way the machine does, and nothing more."""

    def __init__(self, transport_factory, *args, **kwargs):
        self.transport_factory, self.adoptable, self.transport = transport_factory, None, None

    def open(self):
        self.transport = self.transport_factory()
        return self


@pytest.fixture
def real_write_timeout(monkeypatch) -> float:
    """The write timeout host/machsel gives a real spec, read off the transport it builds."""
    monkeypatch.setattr(machsel, "SerialTransport", _RecordingSerial)
    monkeypatch.setattr(machsel, "RealMachine", _OpenOnly)
    machine, emulator = machsel.open_machine(machsel.parse("real:/dev/stub"), IDENTITY, linkio.Clock())
    assert emulator is None
    return machine.transport.write_timeout  # pyright: ignore[reportAttributeAccessIssue] — the stand-in's own attribute


@pytest.mark.parametrize("stall", [0.005, 0.0058, 0.0075, 0.008])
def test_a_5_to_8_ms_stalled_write_on_the_real_port_is_not_a_dead_link(stall, real_write_timeout):
    tp = _transport(stall, real_write_timeout)
    target = b"\x00" * 37  # a TARGET: it goes, late; no LinkClosed
    tp.write(target)
    assert tp.port.written == [target]  # pyright: ignore[reportAttributeAccessIssue] — the stub port records what went out


def test_the_real_port_budget_is_80_ms_and_a_stall_past_it_is_a_dead_link(real_write_timeout):
    assert real_write_timeout == pytest.approx(0.08)
    with pytest.raises(linkio.LinkClosed):
        _transport(0.10, real_write_timeout).write(b"\x00")


def _buf(n: int = 400, delay: int = 10) -> list:
    """A run buffer: (t, cmd, read) per tick at 800 Hz; read is cmd `delay` ticks later (so the fit has a delay to find)."""
    t = np.arange(n) / 800.0
    cmd = np.stack([np.degrees(0.3 * np.sin(2 * np.pi * 1.0 * t + k)) for k in range(6)], axis=1)
    read = np.vstack([np.repeat(cmd[:1], delay, axis=0), cmd[:-delay]])
    return [(float(t[i]), cmd[i].tolist(), read[i].tolist()) for i in range(n)]


