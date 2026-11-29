"""What the real link stands on: a clock, a byte transport and the bring-up event log.

`Clock`: the host's clock for the link. Real hardware: scale 1 (the monotonic clock from the clock's
creation). `scale` < 1 stretches time for the emulator (host/emulator.py): the same wall seconds are
`scale` link seconds, so a loaded computer still keeps up; every link time (tags, timeouts, the tick
schedule) is in link seconds, `wall()` converts a duration for a blocking call.

`Transport`: a byte pipe with timeouts, over pyserial (a CDC port: the G474's USB) or a raw fd (the
emulator's pty). A dead pipe is `LinkClosed`; a timeout is an empty read, not an error.

`EventLog`, `RawLog`: what happened on the link and every byte that crossed it (host/linklog.py, re-exported here).
"""

from __future__ import annotations

import errno
import os
import select
import time
from typing import Protocol

from . import owner
from .linklog import EventLog, RawLog  # noqa: F401 — re-exported

WRITE_TIMEOUT = 0.005  # s a write may wait for the pipe: the tick is 1.25 ms, a CDC write is ~0.1 ms; a stuck one is link trouble
REAL_WRITE_TIMEOUT = 0.08  # s a real CDC port's write may wait: X62 hotfix (the G474 holds 250 ms of silence; 5 ms refused 5-8 ms writes as link loss)


class LinkClosed(OSError):
    """The pipe is gone (unplugged, closed, or a write that cannot go)."""


class LinkError(RuntimeError):
    """The machine cannot be reached or did not answer (not a refusal: that is a ValueError, as the simulator's)."""


class Clock:
    def __init__(self, scale: float = 1.0):
        if not scale > 0:
            raise ValueError(f"clock scale {scale}: need > 0")
        self.scale, self.t0 = scale, time.monotonic()

    def now(self) -> float:
        """Link seconds since the clock was made."""
        return (time.monotonic() - self.t0) * self.scale

    def wall(self, dt: float) -> float:
        """Wall seconds that last `dt` link seconds."""
        return dt / self.scale

    def sleep(self, dt: float) -> None:
        if dt > 0:
            time.sleep(self.wall(dt))


class Transport(Protocol):
    def read(self, timeout: float) -> bytes: ...  # wall s; b"" on timeout; LinkClosed if the pipe is gone

    def write(self, data: bytes) -> None: ...  # LinkClosed if it cannot go

    def close(self) -> None: ...


class SerialTransport:
    """A serial/CDC device through pyserial. The baud rate means nothing to a CDC port (USB bulk); a standard one
    keeps macOS from asking the driver for a custom rate (IOSSIOSPEED), which a pty (the emulator) refuses."""

    def __init__(self, device: str, baud: int = 115200, write_timeout: float = WRITE_TIMEOUT):
        import serial  # noqa: PLC0415 — pyserial: only the real link needs it

        self._serial = serial
        try:
            # exclusive: a second host process (or a terminal program) on the same port would stream TARGETs against ours
            self.port = serial.Serial(device, baud, timeout=0, write_timeout=write_timeout, exclusive=True)
        except (OSError, serial.SerialException) as e:
            busy = "exclusively lock" in str(e) or getattr(e, "errno", None) in (errno.EBUSY, errno.EAGAIN)
            raise LinkClosed(f"{device}: " + (f"already open in another process ({e}; {owner.describe()}): only one host may "
                                              "drive the G474" if busy else str(e))) from e
        self.device = device
        self._wrote = time.monotonic()

    def read(self, timeout: float) -> bytes:
        try:
            ready, _, _ = select.select([self.port.fileno()], [], [], max(timeout, 0.0))
            if not ready:
                return b""
            data = self.port.read(self.port.in_waiting or 1)
        except (OSError, ValueError, self._serial.SerialException) as e:
            raise LinkClosed(f"{self.device}: {e}") from e
        if not data:  # readable, nothing there: the device went (a CDC port hangs up that way)
            raise LinkClosed(f"{self.device}: hung up")
        return data

    def write(self, data: bytes) -> None:
        t0 = time.monotonic()
        try:
            if self.port.write(data) != len(data):
                raise LinkClosed(f"{self.device}: short write")
        except (OSError, ValueError, self._serial.SerialException) as e:
            t1 = time.monotonic()  # which side stalled: the host (a long gap since the last write ended: the thread was not running) or the device (the write itself waited)
            raise LinkClosed(f"{self.device}: {e} (the write waited {1e3 * (t1 - t0):.1f} ms, {1e3 * (t0 - self._wrote):.1f} ms after the previous one ended)") from e
        self._wrote = time.monotonic()

    def close(self) -> None:
        try:
            self.port.close()
        except (OSError, ValueError, self._serial.SerialException):
            pass


class FdTransport:
    """A raw file descriptor (a pty's master or slave, a socket's fd): select for the read, a full write.
    `drop_when_full` (a non-blocking fd): a write that does not all go is LinkClosed at once instead of waiting
    (the emulator's uplink: a G474 does not wait for a PC that does not read)."""

    def __init__(self, fd: int, own: bool = True, drop_when_full: bool = False, write_timeout: float = WRITE_TIMEOUT):
        self.fd, self.own, self.drop, self.write_timeout = fd, own, drop_when_full, write_timeout

    def read(self, timeout: float) -> bytes:
        try:
            ready, _, _ = select.select([self.fd], [], [], max(timeout, 0.0))
            if not ready:
                return b""
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            return b""  # (readable by select, and nothing there by the time of the read: a pty does this; not a closed pipe)
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e
        if not data:
            raise LinkClosed(f"fd {self.fd}: end of file")
        return data

    def write(self, data: bytes) -> None:
        """All of `data`, within `write_timeout`: a write that would block (EAGAIN, a full pipe) is waited for until then and is
        LinkClosed ("stuck") after it; with `drop_when_full` a write that does not all go is LinkClosed at once."""
        view = memoryview(data)
        try:
            if self.drop:
                try:
                    done = os.write(self.fd, view)
                except BlockingIOError:
                    done = 0
                if done != len(view):
                    raise LinkClosed(f"fd {self.fd}: full")
                return
            deadline = time.monotonic() + self.write_timeout
            while view:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise LinkClosed(f"fd {self.fd}: write stuck")
                _, ready, _ = select.select([], [self.fd], [], left)
                if not ready:
                    raise LinkClosed(f"fd {self.fd}: write stuck")
                try:
                    view = view[os.write(self.fd, view):]
                except BlockingIOError:
                    continue  # (writable by select, no room for the write: wait again, within the timeout)
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e

    def close(self) -> None:
        if self.own:
            try:
                os.close(self.fd)
            except OSError:
                pass
