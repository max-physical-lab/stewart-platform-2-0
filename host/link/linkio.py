"""What the real link stands on: a clock, a byte transport and the bring-up event log.

`Clock`: the host's clock for the link. Real hardware: scale 1 (the monotonic clock from the clock's
creation). `scale` < 1 stretches time for the emulator (host/emu/emulator.py): the same wall seconds are
`scale` link seconds, so a loaded computer still keeps up; every link time (tags, timeouts, the tick
schedule) is in link seconds, `wall()` converts a duration for a blocking call.

`Transport`: a byte pipe with timeouts, over pyserial (a CDC port: the G474's USB) or a raw fd (the
emulator's pty). A dead pipe is `LinkClosed`; a timeout is an empty read, not an error.

`EventLog`, `RawLog`: what happened on the link and every byte that crossed it (host/base/eventlog.py).
"""

from __future__ import annotations

import errno
import math
import os
import select
import time
from typing import Protocol

from core import owner
from host.base.fwcfg import const
from host.base.clock import EMU_HANG

WRITE_TIMEOUT = 0.005  # s a write may wait for the pipe (the emulator's pty, and anything not the real port): the tick is 1.25 ms, a CDC write
# is ~0.1 ms there. The real port's budget is REAL_WRITE_TIMEOUT below. Real-port writes (32 link records, 3,625 writes over 2 ms): p50 2.8,
# p90 6.2, p99 16.6 ms; 516 over 5 ms and 1 over 80 ms (max 170 ms): a 5 ms budget would refuse latency, not a dead link. The 5 ms itself has no
# derivation: pty write times are unmeasured.

# The real port's write budget, derived (X43, 2026-11-29). The G474 holds safe after FW_SILENCE_S of host silence (R38). A write may take at most
# half of what the worst loop gap leaves of that budget: a stall the host can ride out is latency, not a dead link. The G474 shares its USB 2.0
# hub with the UVC camera's isochronous stream (felix ioreg): several-ms stalls on its bulk-out are expected, not exceptional.
FW_SILENCE_S = const(
    "USB_QUIET"
)  # s: past this much host silence the firmware reports host_quiet and holds (fw_cfg.h FW_USB_QUIET; it holds at the measured pose for as long as the silence lasts, #945, #953)
WORST_LOOP_GAP_S = 0.0748  # the worst loop gap of the Master's window (11:26–11:30): the faulted run, 74.8 ms; re-derive when a worse gap is seen
REAL_WRITE_TIMEOUT = (
    math.floor((FW_SILENCE_S - WORST_LOOP_GAP_S) / 2 * 100) / 100
)  # 0.08 s: half the rest of the budget, down to 10 ms (the half is a
# safety factor, not derived: no stall-derived margin is computed yet)
WRITE_STALL_S = WRITE_TIMEOUT  # a write slower than this is counted (write_stall_n, write_stall_max_ms in the link's status and log), not a fault
GATHER_S = 0.0005  # s a read that ends mid-frame waits for the rest of the frame (#634). USB CDC hands over 64 bytes at a time, ~0.12 ms apart (felix raw
# log, p50), and a STATUS is four such packets (244-247 bytes): without the wait the pump woke 2,146 times a second for 810 frames
FULL_READ = 2000  # B: a read this big came off a full buffer (macOS hands over at most 2040 B at a read; more is waiting: no wait for the frame's rest, #1115)
REAL_LOCK_WAIT = REAL_WRITE_TIMEOUT  # s a command waits for another thread's write to the real port (LinkCore.lock_wait). The holder's write may take
# REAL_WRITE_TIMEOUT, so the wait is that same bound: one derivation, not two numbers kept equal by hand


class LinkClosed(OSError):
    """The pipe is gone (unplugged, closed, or a write that cannot go)."""


class PortUnavailable(LinkClosed):
    """The device could not be opened, so no pipe was ever made (SerialTransport): nothing was spent on it. `busy`: another process holds the port
    (locked: EAGAIN, EBUSY, "exclusively lock"); `gone`: its node is not there (ENOENT, ENXIO, ENODEV: unplugged, or re-enumerated under another name)."""

    def __init__(self, message: str, busy: bool = False, gone: bool = False):
        super().__init__(message)
        self.busy, self.gone = busy, gone


EMU_WRITE_TIMEOUT = EMU_HANG  # s a write to the emulator's pty may wait (machsel.py gives it to the transport). A stopped emulator's pty fills; the
# link is judged lost after EMU_HANG of its silence, so a write waits no longer than that before it is a loss, not a refusal
EMU_LOCK_WAIT = EMU_WRITE_TIMEOUT  # s a command waits for another thread's write to the emulator (LinkCore.lock_wait). It must outlast the write
# it waits for (the holder waits up to EMU_WRITE_TIMEOUT), so the two share one bound


class Transport(Protocol):
    def read(self, timeout: float) -> bytes: ...  # wall s; b"" on timeout; LinkClosed if the pipe is gone

    def write(self, data: bytes) -> None: ...  # LinkClosed if it cannot go

    def close(self) -> None: ...


def open_serial(device: str, baud: int = 115200, *, timeout: float = 0, write_timeout: float | None = None):
    """The one pyserial opener: every port the host or a bench tool opens goes through here, exclusive: a second
    process (or a terminal program) on the same port would stream against ours. Raises pyserial's errors as they are."""
    import serial  # pyserial: only the real link needs it

    return serial.Serial(device, baud, timeout=timeout, write_timeout=write_timeout, exclusive=True)


def write_within(fd: int, data, budget: float, name: str) -> None:
    """All of `data` to `fd`, LinkClosed ("write stuck") once the fd has taken none of what is left for `budget` s. The deadline is judged only
    by asking the fd: after any wait past it (this thread not run: a process stall, #342) the fd is still asked once with no wait, so bytes it
    takes then are a late write, not a dead link. A fd that says ready and then would block (a pty under load) is asked again until the deadline."""
    view = memoryview(data)
    deadline = time.monotonic() + budget
    try:
        while view:
            _, ready, _ = select.select([], [fd], [], max(deadline - time.monotonic(), 0.0))
            if not ready:
                raise LinkClosed(
                    f"{name}: write stuck ({len(view)} of {len(data)} bytes not taken in {1e3 * budget:.0f} ms)"
                )
            try:
                view = view[os.write(fd, view) :]
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LinkClosed(
                        f"{name}: write stuck ({len(view)} of {len(data)} bytes would block past {1e3 * budget:.0f} ms)"
                    ) from None
    except LinkClosed:
        raise
    except (OSError, ValueError, TypeError) as e:  # (TypeError: a fd of None; ValueError: a negative one)
        raise LinkClosed(f"{name}: {e}") from e


class SerialTransport:
    """A serial/CDC device through pyserial. The baud rate means nothing to a CDC port (USB bulk); a standard one
    keeps macOS from asking the driver for a custom rate (IOSSIOSPEED), which a pty (the emulator) refuses."""

    def __init__(self, device: str, baud: int = 115200, write_timeout: float = WRITE_TIMEOUT):
        import serial  # pyserial: only the real link needs it

        self._serial = serial
        try:
            self.port = open_serial(
                device, baud, timeout=0
            )  # (pyserial's write is not used: write_within below keeps the budget)
        except (OSError, serial.SerialException) as e:
            busy = "exclusively lock" in str(e) or e.errno in (errno.EBUSY, errno.EAGAIN)
            gone = e.errno in (errno.ENOENT, errno.ENXIO, errno.ENODEV)
            raise PortUnavailable(
                f"{device}: "
                + (
                    f"already open in another process ({e}; {owner.holder(device)}): only one host may drive the G474"
                    if busy
                    else str(e)
                ),
                busy=busy,
                gone=gone,
            ) from e
        self.device, self.write_timeout = device, write_timeout
        self._wrote = time.monotonic()

    @classmethod
    def over(cls, port, device: str) -> "SerialTransport":
        """A transport over a port already open (a pyserial.Serial, or a stand-in with its read/write/close): what the constructor does after it
        opens the device."""
        import serial

        tp = cls.__new__(cls)
        tp._serial = serial
        tp.port = port
        tp.device = device
        tp._wrote = time.monotonic()
        tp.write_timeout = REAL_WRITE_TIMEOUT
        return tp

    def read(self, timeout: float) -> bytes:
        try:
            ready, _, _ = select.select([self.port.fileno()], [], [], max(timeout, 0.0))
            if not ready:
                return b""
            data = self.port.read(self.port.in_waiting or 1)
            if (
                data and data[-1] and len(data) < FULL_READ
            ):  # no 0x00 delimiter at the end: the frame's other packets are still coming
                time.sleep(GATHER_S)
                data += self.port.read(self.port.in_waiting)
        except (
            OSError,
            ValueError,
            TypeError,
            self._serial.SerialException,
        ) as e:  # (TypeError: select on a fileno() that is no int, #414)
            raise LinkClosed(f"{self.device}: {e}") from e
        if not data:  # readable, nothing there: the device went (a CDC port hangs up that way)
            raise LinkClosed(f"{self.device}: hung up")
        return data

    def flush_input(
        self,
    ) -> (
        None
    ):  # throw away what the port received and the host has not read (the reader is behind: host/link/lagwatch.py)
        self.port.reset_input_buffer()

    def write(self, data: bytes) -> None:
        """All of `data` on the port's fd (write_within: not pyserial's write, which calls a write that went out a timeout when its thread got
        back from os.write past the deadline: #342, a 158 ms process stall ended the link while the G474 was still inside its silence budget)."""
        t0 = time.monotonic()
        fd = self.port.fd
        if fd is None:  # (pyserial sets None on close: a port closed under the write, #273, a dead link)
            raise LinkClosed(f"{self.device}: closed under the write")
        try:
            write_within(fd, data, self.write_timeout, self.device)
        except LinkClosed as e:
            t1 = time.monotonic()  # which side stalled: the host (a long gap since the last write ended: the thread was not running) or the device (the write itself waited)
            raise LinkClosed(
                f"{e} (the write waited {1e3 * (t1 - t0):.1f} ms, {1e3 * (t0 - self._wrote):.1f} ms after the previous one ended)"
            ) from e
        self._wrote = time.monotonic()

    def close(self) -> None:
        try:
            self.port.close()
        except (OSError, ValueError, self._serial.SerialException):
            pass
