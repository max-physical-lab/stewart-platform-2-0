"""What the real link stands on: a clock, a byte transport and the bring-up event log.

`Clock`: the host's clock for the link. Real hardware: scale 1 (the monotonic clock from the clock's
creation). `scale` < 1 stretches time for the emulator (host/emulator.py): the same wall seconds are
`scale` link seconds, so a loaded computer still keeps up; every link time (tags, timeouts, the tick
schedule) is in link seconds, `wall()` converts a duration for a blocking call.

`Transport`: a byte pipe with timeouts, over pyserial (a CDC port: the G474's USB) or a raw fd (the
emulator's pty). A dead pipe is `LinkClosed`; a timeout is an empty read, not an error.

`EventLog`, `RawLog`: what happened on the link and every byte that crossed it (host/link/linklog.py, re-exported here).
"""

from __future__ import annotations

import errno
import math
import os
import select
import time
from typing import Protocol

from core import owner
from .linklog import EventLog, RawLog  # noqa: F401 — re-exported

WRITE_TIMEOUT = 0.005  # s a write may wait for the pipe (the emulator's pty, and anything not the real port): the tick is 1.25 ms, a CDC write
# is ~0.1 ms there. The real port's budget is REAL_WRITE_TIMEOUT below. Real-port writes (32 link records, 3,625 writes over 2 ms): p50 2.8,
# p90 6.2, p99 16.6 ms; 516 over 5 ms and 1 over 80 ms (max 170 ms): a 5 ms budget would refuse latency, not a dead link. The 5 ms itself has no
# derivation: pty write times are unmeasured.

# The real port's write budget, derived (X43, 2026-11-29). The G474 holds safe after FW_SILENCE_S of host silence (R38). A write may take at most
# half of what the worst loop gap leaves of that budget: a stall the host can ride out is latency, not a dead link. The G474 shares its USB 2.0
# hub with the UVC camera's isochronous stream (felix ioreg): several-ms stalls on its bulk-out are expected, not exceptional.
FW_SILENCE_S = 0.250  # R38: the firmware holds safe after this much host silence
WORST_LOOP_GAP_S = 0.0748  # the worst loop gap of the Master's window (11:26–11:30): the faulted run, 74.8 ms; re-derive when a worse gap is seen
REAL_WRITE_TIMEOUT = math.floor((FW_SILENCE_S - WORST_LOOP_GAP_S) / 2 * 100) / 100  # 0.08 s: half the rest of the budget, down to 10 ms (the half is a
# safety factor, not derived: no stall-derived margin is computed yet)
WRITE_STALL_S = WRITE_TIMEOUT  # a write slower than this is counted (write_stall_n, write_stall_max_ms in the link's status and log), not a fault


class LinkClosed(OSError):
    """The pipe is gone (unplugged, closed, or a write that cannot go)."""


class LinkError(RuntimeError):
    """The machine cannot be reached or did not answer (not a refusal: that is a ValueError, as the simulator's)."""


PAUSED_POLL = 0.005  # wall s a sleeper on a paused clock looks again (a resume is seen within it)
MAX_K = 4.0  # the fastest timescale a simulated machine takes (sim.timescale: the SIM's and the emulator's)
AHEAD = 0.1  # link s the link time may run ahead of the emulator's world before it is held (the cap, Clock.now). Derived from the D26 soak
# on felix (host/emu/timing.py, 2026-12-01): unloaded, the world's lag was at most 15.4 ms in 99 966 passes (every one under 16 ms), so
# 0.1 is 6.5 times the worst normal lag and the cap does not bind on a box that is not overloaded. Under overload (8 spinners on felix) the
# lag reached 150 ms: there the cap holds the time, which is what it is for.
EMU_HANG = 8.0  # wall s without the emulator's world advancing before the link is lost (the emulator stopped running). Derived from the same
# soak: the worst pass gap measured was 2.49 s (one stall in a run on an overloaded felix; 110 ms with 8 spinners, 15.6 ms unloaded), and
# 8 s is 3.2 times that, rounded up to whole seconds. A SIGSTOP shorter than this is latency, not a loss.


def shared_clock() -> str:
    """A new file for a shared Clock (a session's own: two sessions in one process never share one; the session removes it)."""
    import tempfile

    fd, path = tempfile.mkstemp(prefix="sp2-clock-")
    os.close(fd)
    return path


class Clock:
    """Link time: link0 + (monotonic − wall0)·scale. `path`: the state shared through a small mapped file, so another process (the emulator:
    host/emulator.py --clock) reads the same link time (monotonic is the machine's, not the process's); one process sets it (`set_scale`),
    the others read. A scale change rebases link0 at the change, so link time never jumps; scale 0 is paused (link time stands still)."""

    def __init__(self, scale: float = 1.0, path: str | None = None):
        import numpy as np

        if not scale > 0:
            raise ValueError(f"clock scale {scale}: need > 0")
        self.path, self.k = path, float(scale)  # k: the scale a resume goes back to (this process's; the file holds the scale now)
        if path is None:
            self._s = np.zeros(4)  # [seq, link0, wall0, scale]: seq odd while a write is in progress (a seqlock)
        else:
            fresh = not os.path.exists(path) or os.path.getsize(path) != 32
            self._s = np.memmap(path, np.float64, "w+" if fresh else "r+", shape=(4,))
            if not fresh:
                self.k = self.scale or self.k  # (another process made it: read its link time)
                return
        self._write(0.0, time.monotonic(), scale)

    def _write(self, link0: float, wall0: float, scale: float) -> None:
        s = self._s
        s[0] += 1
        s[1], s[2], s[3] = link0, wall0, scale
        s[0] += 1

    def _read(self) -> tuple[float, float, float]:
        s = self._s
        while True:
            q = s[0]
            link0, wall0, scale = float(s[1]), float(s[2]), float(s[3])
            if q == s[0] and q % 2 == 0:
                return link0, wall0, scale

    def detach(self) -> None:
        """Let go of the shared file (its owner closing: the other process is gone): the state from now on is this process's own copy. The
        mapping (and the fd it holds) is freed once no `_read` or `_write` in flight still holds it; never unmapped under a reader."""
        import numpy as np

        if self.path is not None:
            self._s = np.array(self._s)

    @property
    def scale(self) -> float:
        return self._read()[2]

    def now(self) -> float:
        """Link seconds since the clock was made."""
        link0, wall0, scale = self._read()
        return link0 + (time.monotonic() - wall0) * scale

    def at_monotonic(self, mono):
        """Link time at a time.monotonic() instant (another process's stamp: camd's frames), on the current segment (since the last
        scale change: an instant before it maps as if the scale had held). Takes a number or an array."""
        link0, wall0, scale = self._read()
        return link0 + (mono - wall0) * scale

    def set_scale(self, scale: float) -> None:
        """Link seconds per wall second from now on (0: paused); link time goes on from where it is."""
        if not scale >= 0:
            raise ValueError(f"clock scale {scale}: need >= 0")
        t = time.monotonic()
        link0, wall0, old = self._read()
        self._write(link0 + (t - wall0) * old, t, scale)
        if scale > 0:
            self.k = scale

    def rate(self, k: float) -> None:
        """Run at `k` (> 0): from now, or from the resume while paused (sim.timescale)."""
        if not k > 0:
            raise ValueError(f"clock scale {k}: need > 0")
        self.k = k
        if self.scale > 0:
            self.set_scale(k)

    def pause(self, on: bool) -> None:
        """Stop link time (on) or run it again at `k` (sim.pause)."""
        self.set_scale(0.0 if on else self.k)

    def wall(self, dt: float) -> float:
        """Wall seconds that last `dt` link seconds; while paused PAUSED_POLL: every caller waits that long and looks again (a read or a
        wait with no end would never see the resume: select takes no inf)."""
        scale = self.scale
        return dt / scale if scale > 0 else PAUSED_POLL

    def sleep(self, dt: float) -> None:
        """Until `dt` link seconds have passed (a pause in between waits it out)."""
        if dt <= 0:
            return
        end = self.now() + dt
        while (left := end - self.now()) > 0:
            time.sleep(self.wall(left))


class Transport(Protocol):
    def read(self, timeout: float) -> bytes: ...  # wall s; b"" on timeout; LinkClosed if the pipe is gone

    def write(self, data: bytes) -> None: ...  # LinkClosed if it cannot go

    def close(self) -> None: ...


def open_serial(device: str, baud: int = 115200, *, timeout: float = 0, write_timeout: float | None = None):
    """The one pyserial opener (19 §13-D): every port the host or a bench tool opens goes through here, exclusive: a second
    process (or a terminal program) on the same port would stream against ours. Raises pyserial's errors as they are."""
    import serial  # pyserial: only the real link needs it

    return serial.Serial(device, baud, timeout=timeout, write_timeout=write_timeout, exclusive=True)


class SerialTransport:
    """A serial/CDC device through pyserial. The baud rate means nothing to a CDC port (USB bulk); a standard one
    keeps macOS from asking the driver for a custom rate (IOSSIOSPEED), which a pty (the emulator) refuses."""

    def __init__(self, device: str, baud: int = 115200, write_timeout: float = WRITE_TIMEOUT):
        import serial  # pyserial: only the real link needs it

        self._serial = serial
        try:
            self.port = open_serial(device, baud, timeout=0, write_timeout=write_timeout)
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

    def write_some(self, data) -> int:
        """As much of `data` as the fd takes now (a non-blocking fd: 0 when full); LinkClosed on an error. The caller keeps the rest."""
        try:
            return os.write(self.fd, data)
        except BlockingIOError:
            return 0
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e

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
