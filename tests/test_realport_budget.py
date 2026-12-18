"""(1) A real CDC write that stalls 5-8 ms (the write losses seen on the bench: the G474 accepted the bytes 5-8 ms late; here a full pipe drained
that late) is not a dead link: the real port's budget rides it out. (2) The run statistics are computed in a worker process, not a thread of the daemon, and the
worker's answer is the in-process fit (the statistics worker was removed with the legs package in 3417ee79)."""

from __future__ import annotations

import os
import select
import threading
import time

import pytest

from host.session import machsel
from host.link.calmodel import IDENTITY
from host.base.clock import Clock
from host.base.linkvocab import LinkClosed
from host.link import linkio


class StallPort:
    """A port whose device takes nothing for `stall` s: a full pipe (its fd is what the transport writes) that a reader drains `stall` s
    after the write begins. `written` holds the bytes that went out."""

    def __init__(self, stall: float):
        self.r, self.fd = os.pipe()
        os.set_blocking(self.fd, False)
        os.set_blocking(self.r, False)
        self.filled = (
            0  # the filler's bytes: drained exactly, so the write that follows them is never drained with them (#366)
        )
        while True:  # full: the next byte would block
            try:
                self.filled += os.write(self.fd, b"\xff" * 4096)
            except BlockingIOError:
                break
        self.stall, self.written = stall, b""

    def drain_later(self) -> threading.Thread:
        def run() -> None:
            time.sleep(self.stall)
            left = self.filled
            while left:  # (a read-until-empty here took the target too when the transport wrote it mid-drain: written stayed empty)
                select.select([self.r], [], [], 1.0)
                left -= len(os.read(self.r, min(left, 1 << 16)))
            end = time.monotonic() + 0.2  # what the transport wrote after the filler
            while (wait := end - time.monotonic()) > 0:
                if select.select([self.r], [], [], wait)[0]:
                    self.written += os.read(self.r, 1 << 16)

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t


def _transport(stall: float, budget: float) -> linkio.SerialTransport:
    tp = linkio.SerialTransport.over(StallPort(stall), "/dev/stub")
    tp.write_timeout = budget
    return tp


class _RecordingSerial:
    def __init__(self, device, write_timeout=None):
        self.device, self.write_timeout = device, write_timeout


class _OpenOnly:
    """Stands in for RealMachine: `open` builds the transport the way the machine does, and nothing more."""

    def __init__(self, transport_factory, *args, **_kwargs):
        self.transport_factory, self.adoptable, self.transport = transport_factory, None, None

    def open(self):
        self.transport = self.transport_factory()
        return self


@pytest.fixture
def real_write_timeout(monkeypatch) -> float:
    """The write timeout host/machsel gives a real spec, read off the transport it builds. The runner is not its subject: no daemon here."""
    monkeypatch.setenv(
        "SP2_RTCORE", "0"
    )  # the Python runner by choice: on a node with a built daemon the unset choice would take the daemon
    monkeypatch.setattr(machsel, "SerialTransport", _RecordingSerial)
    monkeypatch.setattr(machsel, "RealMachine", _OpenOnly)
    machine, emulator = machsel.open_machine(machsel.parse("real:/dev/stub"), IDENTITY, Clock())
    assert emulator is None
    return machine.transport.write_timeout  # pyright: ignore[reportAttributeAccessIssue] — the stand-in's own attribute


@pytest.mark.parametrize("stall", [0.005, 0.0058, 0.0075, 0.008])
@pytest.mark.usefixtures("real_start_check_off")
def test_a_5_to_8_ms_stalled_write_on_the_real_port_is_not_a_dead_link(stall, real_write_timeout):
    tp = _transport(stall, real_write_timeout)
    target = b"\x00" * 37  # a TARGET: it goes, late; no LinkClosed
    t = tp.port.drain_later()  # pyright: ignore[reportAttributeAccessIssue] — the stub port
    tp.write(target)
    t.join(2.0)
    assert tp.port.written == target  # pyright: ignore[reportAttributeAccessIssue] — the stub port records what went out


@pytest.mark.usefixtures("real_start_check_off")
def test_the_real_port_budget_is_80_ms_and_a_stall_past_it_is_a_dead_link(real_write_timeout):
    assert real_write_timeout == pytest.approx(0.08)
    tp = _transport(0.10, real_write_timeout)
    tp.port.drain_later()  # pyright: ignore[reportAttributeAccessIssue] — the stub port
    with pytest.raises(LinkClosed, match="write stuck"):
        tp.write(b"\x00")
