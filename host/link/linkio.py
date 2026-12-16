"""What the real link stands on: a clock, a byte transport and the bring-up event log.

`Clock`: the host's clock for the link. Real hardware: scale 1 (the monotonic clock from the clock's
creation). `scale` < 1 stretches time for the emulator (host/emu/emulator.py): the same wall seconds are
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
import threading
import time
from typing import Callable, Protocol

from core import owner
from .fwcfg import const
from .clockfile import Records
from .linklog import EventLog, RawLog  # noqa: F401 — re-exported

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


class LinkError(RuntimeError):
    """The machine cannot be reached or did not answer (not a refusal: that is a ValueError, as the simulator's)."""


class PortOpenError(LinkError):
    """The device could not be opened (linksup's `_connect` wrapping a PortUnavailable, its `busy` and `gone` kept): the attempt cost nothing, so
    whoever paces the next one (host/served/relink.py) does not treat it as an open that spent a link."""

    def __init__(self, message: str, busy: bool = False, gone: bool = False):
        super().__init__(message)
        self.busy, self.gone = busy, gone


class Unanswered(LinkError):
    """A command the G474 did not answer while its STATUS still flowed (realmachine.power: the link is then declared lost, the G474 not
    hearing us). Kept apart from a link that dropped under the command: with every leg silent it is the drives' state (a reboot waits on a
    drive with no motor power: host/served/realsession.py reprobe), not the board's silence."""


class LinkBusy(LinkError):
    """A write could not take the pipe within the lock wait: the frame was not sent. Contention, not a dead pipe, so it is never a loss by itself
    (a holder that overran its write budget fails its own write, which declares the loss)."""


PAUSED_POLL = 0.005  # wall s a sleeper on a paused clock looks again (a resume is seen within it)
MAX_K = 4.0  # the fastest timescale a simulated machine takes (sim.timescale: the SIM's and the emulator's)
AHEAD = 0.002  # link s the link time may run ahead of the emulator's world before it is held (the cap, Clock.now). Every read and frame the host
# takes from a held world is this much older than it says, and a command meets the plant this much late. The real machine has no such lead (its physics
# never waits for a CPU), so it is kept near the emulator's own step: measured 12-13 (#897, a 6 mm sweep to 2.6 Hz, the emulator stopped 30 ms in every
# 150 ms), at 20 ms the tracking error rose with the host's load (rms 0.41-0.42 against 0.34 mm, peak 1.7-1.8 against 0.9) and 75-82 of 4800 ticks were
# late; at 2 ms the error is the unloaded one and 13-20 are late; unloaded, 0-5 late either way. Far under the firmware's read limit (FW_READ_FRESH 0.1 s).
EMU_HANG = 8.0  # wall s without the emulator's world advancing before the link is lost (the emulator stopped running). Derived from the same
# measurements: the worst pass gap was 2.49 s (one run on an overloaded felix; 110 ms with 8 spinners, 15.6 ms unloaded); 8 s is about 3.2 times
# that, rounded up. A SIGSTOP shorter than this is latency, not a loss. Same caveat: re-derive under a stated load.


HOLD_MAX = EMU_HANG  # wall s the emulator's world may stay AHEAD behind the link without catching up before the link is judged lost. A stopped world
# is judged at EMU_HANG since its last advance; a world that creeps forward under load without catching up is judged at the same bound since it was
# last caught up. One bound, not a second measurement: a creeping world is no better for the link's budgets than a stopped one, and a stop shorter than
# EMU_HANG is latency either way (test_emu_stall: 2 s stops). The caught-up instant comes after the advance instant in a stop, so the stop bound fires first.


REBASE_LAG = AHEAD  # link s: the hub restarts its segment at the capped time once the cap has held its link time this far behind the segment (a
# stall's time is not repaid when the emulator runs again: the next segment starts from the held time)
EMU_WRITE_TIMEOUT = EMU_HANG  # s a write to the emulator's pty may wait (machsel.py gives it to the transport). A stopped emulator's pty fills; the
# link is judged lost after EMU_HANG of its silence, so a write waits no longer than that before it is a loss, not a refusal
EMU_LOCK_WAIT = EMU_WRITE_TIMEOUT  # s a command waits for another thread's write to the emulator (LinkCore.lock_wait). It must outlast the write
# it waits for (the holder waits up to EMU_WRITE_TIMEOUT), so the two share one bound
HELD_POLL = 0.001  # wall s a waiter looks again while the link is held: a resume is seen within it. 1 kHz, a poll on the clock: a hold is bounded by
# HOLD_MAX, so the cost is bounded too (~1000 wake-ups/s on the waiting thread for at most that long)
_N = 12  # float64s in the shared file: the hub's segment [0:4] (version, link0, wall0, scale), the emulator's progress [4:8] (version, world, advanced,
# caught) and its capacity [8:12] (version, plant s per wall s of its serving loop's own work)


def shared_clock() -> str:
    """A new file for a shared Clock (a session's own: two sessions in one process never share one; the session removes it)."""
    import tempfile

    fd, path = tempfile.mkstemp(prefix="sp2-clock-")
    os.close(fd)
    return path


def _cap_of(p: tuple[float, float, float] | None, m: float) -> float | None:
    """Clock._cap on the emulator's progress p (world, advanced, caught; None: none published) at monotonic m."""
    if p is None or m - p[1] > EMU_HANG or m - p[2] > HOLD_MAX:
        return None
    return p[0] + AHEAD


def _pinned(lin: float, cap: float | None) -> bool:
    """The cap is binding: the segment's line is at or past it. At equality the time is the cap itself, so a rebase that restarts the
    segment at the cap (now) leaves it pinned: now() and held() read the same state, whatever the instant they are asked at."""
    return cap is not None and lin >= cap


class Clock:
    """Link time. Two records in one small mapped file (`path`), each with exactly one writer; each record is read and written under the file's
    lock (host/link/clockfile.py):

    - the hub's segment [version, link0, wall0, scale]: link time is link0 + (monotonic − wall0)·scale. Written only by the owner (the process
      that made the file, or path None); `set_scale` rebases it at the capped `now()`, and a cap held too long rebases it too.
    - the emulator's progress [version, world, advanced, caught]: the emulator's world in link time; the monotonic instant the world last
      advanced (a publish of an unmoved world leaves it, so a stalled world is a silence); and the instant the world was last within AHEAD of
      the segment's line (caught up). Written only by the emulator (`publish`). Until it is published there is no cap (the real machine never
      publishes).

    `now()` = min(segment, world + AHEAD) while the world is AHEAD behind: the emulated machine holds link time, so a starved emulator slows the
    emulated system instead of expiring its budgets. The cap is released when the world has been silent for EMU_HANG or behind for HOLD_MAX
    (the link is then judged lost by host/link/linksup.py). Monotone per process. Without a progress record, `now()` is the segment itself
    (the real machine, I2)."""

    def __init__(self, scale: float = 1.0, path: str | None = None, mono: Callable[[], float] = time.monotonic):
        if not scale > 0:
            raise ValueError(f"clock scale {scale}: need > 0")
        self.path, self.k, self._mono = path, float(scale), mono
        self._lock = (
            threading.Lock()
        )  # this process's writers (set_scale, a rebase); each record still has one writer across processes
        self.recs = Records(path, _N)
        self.owner = self.recs.owner
        self._last = -math.inf  # the last link time this process returned: now() never goes back
        self._held = False  # the last now() was capped (the owner's release restarts the segment at it)
        if not self.owner:
            self.k = self.scale or self.k  # (another process made it: read its link time)
            return
        if not self.recs.write(0, (0.0, self._mono(), scale)):  # (a fresh file: nobody else holds it yet)
            raise OSError(f"clock file {path}: its segment is locked at creation")

    def detach(self) -> None:
        """Let go of the shared file (its owner closing: the other process is gone): the state from now on is this process's own copy."""
        self.recs.detach()

    @property
    def scale(self) -> float:
        return self.recs.read(0)[3]

    @property
    def segment_version(self) -> int:
        return int(self.recs.read(0)[0])

    def _segment(self) -> tuple[float, float, float]:
        _, link0, wall0, scale = self.recs.read(0)
        return link0, wall0, scale

    def linear(self) -> float:
        """The segment's line alone, uncapped: what the emulator paces on (its world follows this, never the capped now())."""
        link0, wall0, scale = self._segment()
        return link0 + (self._mono() - wall0) * scale

    def _progress(self) -> tuple[float, float, float] | None:
        """(world link time, instant it last advanced, instant it was last caught up) of the emulator's last publish; None: none yet."""
        v, world, advanced, caught = self.recs.read(4)
        return None if v == 0 else (world, advanced, caught)

    def _both(self) -> tuple[tuple[float, float, float], tuple[float, float, float] | None]:
        """(segment, progress) read together: the same as `_segment()` and `_progress()` in one lock (`Records.read_pair`), where `now()` took two."""
        (_, link0, wall0, scale), (v, world, advanced, caught) = self.recs.read_pair()
        return (link0, wall0, scale), (None if v == 0 else (world, advanced, caught))

    def _cap(self, m: float) -> float | None:
        """The cap on link time at monotonic m: the emulator's world + AHEAD while it advanced within EMU_HANG and was caught up within HOLD_MAX,
        else None. A silent or never-catching emulator holds nothing: link time runs on, so the hub can lose the link and reconnect."""
        return _cap_of(self._progress(), m)

    def _capped(self, m: float) -> float:
        link0, wall0, scale = self._segment()
        lin = link0 + (m - wall0) * scale
        cap = self._cap(m)
        return lin if cap is None else min(lin, cap)

    def now(self) -> float:
        """Link seconds since the clock was made, held while the emulator's world is behind (see the class docstring)."""
        with self._lock:  # (a rebase in another thread of this process must not interleave)
            m = self._mono()
            (link0, wall0, scale), progress = (
                self._both()
            )  # (one lock for both records: the tick reads the clock several times)
            lin = link0 + (m - wall0) * scale
            cap = _cap_of(progress, m)
            t = lin if cap is None else min(lin, cap)
            holding = _pinned(lin, cap)
            if (
                self.owner and cap is None and self._held
            ):  # released: the segment restarts at the held time, so the release does not jump
                t = self._last
                holding = not self.recs.write(
                    0, (t, m, scale)
                )  # (a restart the lock kept out is retried on the next call)
            elif self.owner and cap is not None and lin - t > REBASE_LAG:
                self.recs.write(
                    0, (t, m, scale)
                )  # the hub: the cap held the time, so the segment restarts at it (a stall's time is not repaid)
            t = max(t, self._last)
            self._held = holding
            self._last = t
            return t

    def mono(self) -> float:
        """The wall clock this link time is made from (s, monotonic): what a hold, in which link time stands still, is timed on."""
        return self._mono()

    def held(self) -> bool:
        """The emulator's world holds link time (the segment is ahead of the cap): time stands still while the machine catches up."""
        m = self._mono()
        link0, wall0, scale = self._segment()
        return _pinned(link0 + (m - wall0) * scale, self._cap(m))

    def capacity(self) -> float | None:
        """Plant s per wall s the emulator says it can run flat out (None: it has not said; the real machine never does)."""
        v, k, _, _ = self.recs.read(8)
        return None if v == 0 else k

    def publish(self, world: float, capacity: float | None = None) -> bool:
        """The emulator's world in link time (its plant time mapped by base and c0). Emulator only. The advance instant moves only when the world
        moved; the caught-up instant moves while the world is within AHEAD of the line. False if the record stayed locked past its wait: the last
        published record stands, which the watch reads as a stall. `capacity`: newly measured (None: the last one stands)."""
        with self._lock:
            if capacity is not None:
                self.recs.write(8, (capacity, 0.0, 0.0))
            m = self._mono()
            p = self._progress()
            advanced = m if p is None or world != p[0] else p[1]
            caught = m if p is None or self.linear() - world <= AHEAD else p[2]
            return self.recs.write(4, (world, advanced, caught))

    def world_link(self) -> float | None:
        """The emulator's published world in link time (None: it has not published, the real machine). The TARGETs at or before it are due."""
        p = self._progress()
        return None if p is None else p[0]

    def world_wall(self) -> float | None:
        """The monotonic instant the emulator's world last advanced (None: it has not published). The hub's liveness check (I4)."""
        p = self._progress()
        return None if p is None else p[1]

    def world_silence(self) -> float | None:
        """Wall s since the emulator's world last advanced (None: it has not published). The hub's liveness check (I4): the real machine never publishes."""
        w = self.world_wall()
        return None if w is None else self._mono() - w

    def world_behind(self) -> float | None:
        """Wall s since the emulator's world was last caught up with the link (None: it has not published). Its hard bound is HOLD_MAX."""
        p = self._progress()
        return None if p is None else self._mono() - p[2]

    def at_monotonic(self, mono):
        """Link time at a time.monotonic() instant (another process's stamp: camd's frames), on the current segment (since the last scale change:
        an instant before it maps as if the scale had held), clamped to now() while the emulator's world caps the time. Takes a number or an array."""
        import numpy as np

        link0, wall0, scale = self._segment()
        v = link0 + (mono - wall0) * scale
        return v if self._progress() is None else np.minimum(v, self.now())

    def set_scale(self, scale: float) -> None:
        """Link seconds per wall second from now on (0: paused); link time goes on from where it is (the capped time: a held time stays held)."""
        if not scale >= 0:
            raise ValueError(f"clock scale {scale}: need >= 0")
        self.govern(scale)
        if scale > 0:
            self.k = scale

    def govern(self, scale: float) -> None:
        """The segment runs at `scale` from now on while `k`, the rate asked for, stands (host/served/emurate.py, below it)."""
        with self._lock:
            m = self._mono()
            if not self.recs.write(0, (self._capped(m), m, scale)):
                raise OSError(
                    "clock: the segment stayed locked past its wait (a stopped process holds it): the scale is not set"
                )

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
        """Wall seconds that last `dt` link seconds; while paused, or held: PAUSED_POLL / HELD_POLL, so every caller looks again soon (a resume is
        seen within it: select takes no inf)."""
        m = self._mono()
        link0, wall0, scale = self._segment()  # (one read of the segment: held() and `scale` each read it again)
        if _pinned(link0 + (m - wall0) * scale, self._cap(m)):
            return HELD_POLL
        return dt / scale if scale > 0 else PAUSED_POLL

    def sleep(self, dt: float) -> None:
        """Until `dt` link seconds have passed (a pause or a hold in between waits it out)."""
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
        tp._serial, tp.port, tp.device, tp._wrote, tp.write_timeout = (
            serial,
            port,
            device,
            time.monotonic(),
            REAL_WRITE_TIMEOUT,
        )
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
            write_within(self.fd, data, self.write_timeout, f"fd {self.fd}")
        except LinkClosed:
            raise
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e

    def close(self) -> None:
        if self.own:
            try:
                os.close(self.fd)
            except OSError:
                pass
