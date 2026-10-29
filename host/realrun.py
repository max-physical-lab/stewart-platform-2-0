"""The host's tick loop on the wall clock, for a real (or emulated) machine: host/runner.py's role without a simulation.

Every 1/rate link seconds: the machine's status in, `Host.tick(t, status)`, the crank angles out with the tick's
actual time as their tag (as the simulated link's: host/runner.py) (host/machine.py `send`). One thread; the host and its mode are touched only under `lock`
(the session's commands take it too). A tick that runs a whole period late is counted (`overruns`) and the
schedule restarts from now: no burst of catch-up frames, since the G474 plays frames out at their tags
(g474-delivery.md §2) and a crowd of late ones is worse than one skipped. The lateness of every tick against
its schedule is kept (`jitter`: the host's own, beside host/usb.py TICK_JITTER's assumed 30 µs σ).

A tick that raises (a mode's bug, a pose with no IK) is the host's death: the drives are told `stop` (braked and
holding) and the loop ends; `failed` says why. A machine that cannot be read (LinkError) skips the tick, counted.
"""

from __future__ import annotations

import sys
import threading
import time

import numpy as np

from .host import Host
from .linkio import Clock, LinkError
from .rate import RATE

SPIN = 1.5e-3  # wall s before a tick the loop stops sleeping and yields instead (time.sleep wakes ~1 ms late on a loaded Mac)
KEEP = 8192  # tick latenesses kept


class RealRunner:
    def __init__(self, host: Host, machine, clock: Clock, rate: float = RATE, log=None):
        self.host, self.machine, self.clock, self.rate, self.log = host, machine, clock, rate, log
        self.lock = threading.RLock()
        self.next = clock.now()  # link s of the next tick
        self.ticks = self.overruns = self.skipped = 0
        self.late = np.zeros(KEEP)
        self.failed: str | None = None
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        sys.setswitchinterval(5e-4)  # the reader thread gets the GIL within 0.5 ms of a frame, not 5
        self.next = self.clock.now() + 1 / self.rate
        self.thread = threading.Thread(target=self._loop, name="host-tick", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self.thread is not None:
            self.thread.join(2.0)

    def _wait(self, t: float) -> None:
        """Until link time t: asleep to just before, then yielding (time.sleep(0) lets the reader and the log run)."""
        c = self.clock
        left = c.wall(t - c.now())
        if left > SPIN:
            time.sleep(left - SPIN)
        while c.now() < t:
            time.sleep(0)

    def _loop(self) -> None:
        period = 1 / self.rate
        while not self._stop.is_set():
            self._wait(self.next)
            now = self.clock.now()
            try:
                with self.lock:
                    self._tick(now)
            except Exception as e:  # the host died
                self._die(e)
                return
            self.late[self.ticks % KEEP] = now - self.next
            self.ticks += 1
            if now - self.next >= period:  # a whole period late: restart the schedule from now
                self.overruns += 1
                self.next = now + period
            else:
                self.next += period

    def _tick(self, t: float) -> None:
        try:
            st = self.machine.status()
        except LinkError:
            self.skipped += 1
            return
        self.machine.send(self.host.tick(t, st), t)

    def _die(self, e: Exception) -> None:
        self.failed = f"{type(e).__name__}: {e}"
        if self.log is not None:
            self.log.add("host_died", why=self.failed)
        try:
            self.machine.power("stop")  # braked and holding: never released
        except (ValueError, LinkError):
            pass  # (refused: nothing was running; no answer: the G474's own 250 ms)

    def jitter(self) -> dict:
        """Tick lateness (ms): the median, p99, and max over the last KEEP ticks."""
        n = min(self.ticks, KEEP)
        if n == 0:
            return {"n": 0}
        late = self.late[:n] * 1e3
        return {"n": self.ticks, "p50_ms": float(np.median(late)), "p99_ms": float(np.percentile(late, 99)),
                "max_ms": float(late.max()), "overruns": self.overruns, "skipped": self.skipped}
