"""What the real link stands on: a clock, a byte transport and the bring-up event log.

`Clock`: the host's clock for the link. Real hardware: scale 1 (the monotonic clock from the clock's
creation). `scale` < 1 stretches time for the emulator (host/emulator.py): the same wall seconds are
`scale` link seconds, so a loaded computer still keeps up; every link time (tags, timeouts, the tick
schedule) is in link seconds, `wall()` converts a duration for a blocking call.

`Transport`: a byte pipe with timeouts, over pyserial (a CDC port: the G474's USB) or a raw fd (the
emulator's pty). A dead pipe is `LinkClosed`; a timeout is an empty read, not an error.

`EventLog`: what happened on the link, in order, for the bring-up (lessons-from-1.0 E: everything is
kept, nothing filtered): a ring in memory and, with a path, one JSON object a line.
"""

from __future__ import annotations

import json
import os
import select
import threading
import time
from collections import deque
from pathlib import Path
from typing import Protocol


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

    def __init__(self, device: str, baud: int = 115200, write_timeout: float = 0.2):
        import serial  # noqa: PLC0415 — pyserial: only the real link needs it

        self._serial = serial
        try:
            self.port = serial.Serial(device, baud, timeout=0, write_timeout=write_timeout)
        except (OSError, serial.SerialException) as e:
            raise LinkClosed(f"{device}: {e}") from e
        self.device = device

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
        try:
            if self.port.write(data) != len(data):
                raise LinkClosed(f"{self.device}: short write")
        except (OSError, ValueError, self._serial.SerialException) as e:
            raise LinkClosed(f"{self.device}: {e}") from e

    def close(self) -> None:
        try:
            self.port.close()
        except (OSError, ValueError, self._serial.SerialException):
            pass


class FdTransport:
    """A raw file descriptor (a pty's master or slave, a socket's fd): select for the read, a full write.
    `drop_when_full` (a non-blocking fd): a write that does not all go is LinkClosed at once instead of waiting
    (the emulator's uplink: a G474 does not wait for a PC that does not read)."""

    def __init__(self, fd: int, own: bool = True, drop_when_full: bool = False):
        self.fd, self.own, self.drop = fd, own, drop_when_full

    def read(self, timeout: float) -> bytes:
        try:
            ready, _, _ = select.select([self.fd], [], [], max(timeout, 0.0))
            if not ready:
                return b""
            data = os.read(self.fd, 4096)
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e
        if not data:
            raise LinkClosed(f"fd {self.fd}: end of file")
        return data

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        try:
            if self.drop:
                if os.write(self.fd, view) != len(view):
                    raise LinkClosed(f"fd {self.fd}: full")
                return
            while view:
                _, ready, _ = select.select([], [self.fd], [], 0.2)
                if not ready:
                    raise LinkClosed(f"fd {self.fd}: write stuck")
                view = view[os.write(self.fd, view):]
        except (OSError, ValueError) as e:  # (BlockingIOError: full)
            raise LinkClosed(f"fd {self.fd}: {e}") from e

    def close(self) -> None:
        if self.own:
            try:
                os.close(self.fd)
            except OSError:
                pass


class EventLog:
    """Thread-safe: `add(kind, **fields)` stamps the event with the link clock and keeps it."""

    def __init__(self, path: str | Path | None = None, clock: Clock | None = None, keep: int = 5000):
        self.clock, self.ring, self.lock = clock or Clock(), deque(maxlen=keep), threading.Lock()
        self.file = None
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.file = open(path, "a", buffering=1)

    def add(self, kind: str, **fields) -> dict:
        ev = {"t": round(self.clock.now(), 6), "kind": kind, **fields}
        with self.lock:
            self.ring.append(ev)
            if self.file is not None:
                self.file.write(json.dumps(ev, default=str) + "\n")
        return ev

    def events(self, kind: str | None = None) -> list:
        with self.lock:
            return [e for e in self.ring if kind is None or e["kind"] == kind]

    def close(self) -> None:
        with self.lock:
            if self.file is not None:
                self.file.close()
                self.file = None
