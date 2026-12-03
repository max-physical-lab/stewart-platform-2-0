"""#273: a port closed under a write is link loss, never a crash. The host-tick thread writes a TARGET while the reader (or a close) drops the pipe:
pyserial then reads `self.fd` as None inside `select` and raises TypeError, which escaped the host ("the host died"). Covers the transport (a
pyserial-shaped port closed between its open check and its select), the link (a drop must wait for the write in flight), and the stop worker
(its G474 stop is a `_write` too, host/cranklevel/stoptail.py -> RealMachine._stop)."""

from __future__ import annotations

import os
import select
import threading
import time
import tty
from typing import Any

import numpy as np
import pytest
import serial

from host.link import wire
from host.link.calmodel import IDENTITY
from host.link.linkio import Clock, EventLog, LinkClosed, SerialTransport
from host.machine.realmachine import RealMachine


class PySerialLike:
    """The write of pyserial's serialposix.Serial, step for step (is_open check, os.write on `fd`, then select on `fd` for the write timeout).
    `between` runs after the open check and before the select: where a close from another thread lands."""

    def __init__(self, between) -> None:
        self.is_open = True
        self.fd: Any = os.open(os.devnull, os.O_RDWR)  # (None once closed, as pyserial sets it)
        self._abort_r, self._abort_w = os.pipe()
        self.between = between

    def write(self, data: bytes) -> int:
        if not self.is_open:
            raise serial.PortNotOpenError()
        os.write(self.fd, data)
        self.between()
        select.select([self._abort_r], [self.fd], [], 0.05)  # fd is None after a close: TypeError inside select
        return len(data)

    def close(self) -> None:
        if self.is_open:
            os.close(self.fd)
            self.fd, self.is_open = None, False


def test_a_port_closed_under_a_write_is_link_loss_not_a_type_error():
    """Before the fix: the TypeError from select(..., [None]) escapes SerialTransport.write. After: LinkClosed, the loss path."""
    holder: dict[str, Any] = {}
    port = PySerialLike(between=lambda: holder["tp"].port.close())
    tp = SerialTransport.over(port, "/dev/stub")  # (no device: the port is the stub)
    holder["tp"] = tp
    with pytest.raises(LinkClosed, match="closed"):
        tp.write(b"\x00" * 8)


@pytest.fixture
def pty():
    master, slave = os.openpty()
    tty.setraw(slave)
    yield os.ttyname(slave), master, slave
    for fd in (master, slave):
        try:
            os.close(fd)
        except OSError:
            pass


def test_a_real_pyserial_port_closed_before_the_write_is_link_loss(pty):
    """The other side of the same race (the close came first): pyserial's PortNotOpenError is mapped as before."""
    tp = SerialTransport(pty[0])
    tp.close()
    with pytest.raises(LinkClosed):
        tp.write(b"\x00" * 8)


class GatedPipe:
    """A transport whose write is in flight until `release` is set; records whether a close landed inside a write."""

    def __init__(self) -> None:
        self.in_write = threading.Event()
        self.release = threading.Event()
        self.writing = False
        self.closed = False
        self.closed_during_write = False
        self.written: list[bytes] = []

    def read(self, timeout: float) -> bytes:
        time.sleep(min(timeout, 0.002))
        return b""

    def write(self, data: bytes) -> None:
        self.writing = True
        self.in_write.set()
        self.release.wait(5)
        self.written.append(data)
        self.writing = False

    def close(self) -> None:
        self.closed_during_write = self.writing
        self.closed = True


def _live_with(pipe: GatedPipe) -> RealMachine:
    clock = Clock()
    m = RealMachine(lambda: pipe, IDENTITY, clock, EventLog(clock=clock), link_timeout=0.5)
    m.link.tp = pipe
    m.link.mark_up()
    return m


def _drop_later(m: RealMachine) -> threading.Thread:
    t = threading.Thread(target=m.link.drop_pipe, daemon=True)
    t.start()
    return t


def test_a_pipe_is_not_closed_under_a_write_in_flight_on_the_tick():
    """The tick's TARGET is in flight when the reader declares the loss and lets the pipe go: the close waits for the write (the write lock
    serialises them), so the port is never closed under the write."""
    pipe = GatedPipe()
    m = _live_with(pipe)
    writer = threading.Thread(target=lambda: m.link.write(wire.Target(1.0, np.zeros(6))), daemon=True)
    writer.start()
    assert pipe.in_write.wait(2)
    dropper = _drop_later(m)
    time.sleep(0.05)
    assert not pipe.closed, "the close must wait for the write in flight"
    pipe.release.set()
    writer.join(2)
    dropper.join(2)
    assert len(pipe.written) == 1 and pipe.closed and not pipe.closed_during_write


def test_the_stop_worker_write_is_serialised_with_the_close_too():
    """The stop worker (host/cranklevel/stoptail.py) sends its G474 stop through RealMachine.power -> _stop -> LinkCore.write: during a
    loss in progress that is the `_write` path, so the same close race applies to it."""
    pipe = GatedPipe()
    m = _live_with(pipe)
    m.link.lost = "link loss in progress"  # _stop takes the loss-in-progress branch: a direct _write of the stop
    stop = threading.Thread(target=lambda: m.power("stop"), daemon=True)
    stop.start()
    assert pipe.in_write.wait(2)
    dropper = _drop_later(m)
    time.sleep(0.05)
    assert not pipe.closed
    pipe.release.set()
    stop.join(2)
    dropper.join(2)
    assert len(pipe.written) == 1 and pipe.closed and not pipe.closed_during_write


def test_a_frame_that_waited_while_the_pipe_was_replaced_is_not_sent_and_is_no_loss():
    """The pipe was let go and a NEW one connected while this frame waited for the write lock: the frame was prepared for the old pipe, so it
    is not sent (LinkBusy: the next tick sends the next frame), and it is not a loss — LinkClosed there would make the caller drop the
    healthy new connection."""
    from host.link.linkio import LinkBusy

    old, new = GatedPipe(), GatedPipe()
    new.release.set()
    m = _live_with(old)
    holder = threading.Thread(target=lambda: m.link.write(wire.Target(1.0, np.zeros(6))), daemon=True)
    holder.start()
    assert old.in_write.wait(2)  # the first write holds the lock
    out: dict = {}

    def waiter():
        try:
            m.link.write(wire.Target(2.0, np.zeros(6)))
            out["r"] = "sent"
        except Exception as e:  # (the outcome is the assertion)
            out["r"] = e

    w = threading.Thread(target=waiter, daemon=True)
    w.start()
    time.sleep(0.05)  # the second frame now waits for the lock, holding the old pipe
    m.link.tp = new  # a reconnect replaced the pipe meanwhile
    old.release.set()
    holder.join(2)
    w.join(2)
    assert isinstance(out.get("r"), LinkBusy), out
    assert new.written == [] and not new.closed, "the frame for the old pipe reached the new one, or the new pipe was dropped"
