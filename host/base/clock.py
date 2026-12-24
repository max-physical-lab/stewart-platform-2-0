"""The link clock: one link time for the host and the emulator, shared through a file."""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Callable
from host.base.clockfile import Records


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
# stall the hub reads through is not repaid when the emulator runs again: the next segment starts from the held time). A release is the segment's
# line in every process that reads the file: a span the hub did not read through is repaid, alike in the hub and the daemon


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
    lock (host/base/clockfile.py):

    - the hub's segment [version, link0, wall0, scale]: link time is link0 + (monotonic − wall0)·scale. Written only by the owner (the process
      that made the file, or path None); `set_scale` rebases it at the capped `now()`, and a cap held too long rebases it too.
    - the emulator's progress [version, world, advanced, caught]: the emulator's world in link time; the monotonic instant the world last
      advanced (a publish of an unmoved world leaves it, so a stalled world is a silence); and the instant the world was last within AHEAD of
      the segment's line (caught up). Written only by the emulator (`publish`). Until it is published there is no cap (the real machine never
      publishes).

    `now()` = min(segment, world + AHEAD) while the world is AHEAD behind: the emulated machine holds link time, so a starved emulator slows the
    emulated system instead of expiring its budgets. The cap is released when the world has been silent for EMU_HANG or behind for HOLD_MAX. Monotone per process. Without a progress record, `now()` is the segment itself
    (the real machine, I2). Link time is one function of the file, the same in every process that reads it (rtcore/testdata/link_clock_golden.json
    pins the daemon's reader to it): a released cap is the segment's line for the owner too. A time only the owner has read, such as its last held
    time, is not in the file: a segment restarted there would leave every other reader ahead of the owner, and the daemon's tick, paced on its
    own monotone link time, would answer nothing until the owner's time caught up (#1841)."""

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
            segment, world_record, fresh = self.recs.read_pair()
            _, link0, wall0, scale = segment
            v, world, advanced, caught = world_record
            progress = None if v == 0 else (world, advanced, caught)
            lin = link0 + (m - wall0) * scale
            cap = _cap_of(progress, m)
            t = lin if cap is None else min(lin, cap)
            if self.owner and fresh and cap is not None and lin - t > REBASE_LAG:
                self.recs.write_segment_if_pair(segment, world_record, (t, m, scale))
            t = max(t, self._last)
            self._last = t
            return t

    def arrival(self, stamp: float) -> float:
        """now() as a message arrives that another process stamped with its link time `stamp`. Where that process reads this file, the time it read has
        been reached, and now() is no earlier from here on: a read that meets a locked file gives the last record this process read, which can be
        behind a message that is already in. Without a file (the real machine) the sender counts from its own start, and its stamp says nothing about
        this clock; nor does NaN, a sender that could not tell the time."""
        if self.path is not None:
            with self._lock:
                if stamp > self._last:
                    self._last = stamp
        return self.now()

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
