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

from .host import Hold, Host
from .linkio import Clock, LinkError
from .rate import RATE

SPIN = 1.5e-3  # wall s before a tick the loop stops sleeping and yields instead (time.sleep wakes ~1 ms late on a loaded Mac)
KEEP = 8192  # tick latenesses kept
JUMP = np.radians(2.0)  # rad: what one tick may change any crank's angle sent (1600°/s at 800 Hz: no planned move comes near it)
ENABLE_GAP = np.radians(3.0)  # rad: the first angles sent with the drives on may differ from what they read by this much


class RealRunner:
    def __init__(self, host: Host, machine, clock: Clock, rate: float = RATE, log=None, sensor=None):
        """sensor: the camera on the tick (host/realsensor.py RealSensor; None: no camera), its frames in before each tick."""
        self.host, self.machine, self.clock, self.rate, self.log = host, machine, clock, rate, log
        self.sensor = sensor
        self.sensor_fault: str | None = None  # the camera's first fault: kept; the host holds at once (_look)
        self.lock = threading.RLock()
        self.next = clock.now()  # link s of the next tick
        self.ticks = self.overruns = self.skipped = 0
        self.late = np.zeros(KEEP)
        self.failed: str | None = None
        self._sent: np.ndarray | None = None  # the last angles sent while the drives were on (the jump guard's reference)
        self.sent_log: list | None = None  # while a recording runs: (link s, crank angles sent) per tick (host/realrecord.py Recording)
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    def attach(self, host) -> None:
        """The one tick's host from now on (the platform's Host, or a rig's own host object with the same `tick(t, status)`, `frame`, `mode`
        and `setpoint`): a running runner is stopped and started again on it, so the old host is never ticked after the new one is set."""
        running = self.thread is not None and self.thread.is_alive()
        if running:
            self.stop()
        self.host = host
        self._stop.clear()
        if running:
            self.start()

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
        if (sensor := self.sensor) is not None:
            self._look(sensor)
        q = self.host.tick(t, st)
        if st.state == "on":  # the drives follow: a jump is told to nothing (2026-11-27: Enable, each crank 9° at once, the rods torn apart)
            ref, what = (self._sent, "the last tick's") if self._sent is not None else (st.q, "the drives' read")
            gap = np.abs(np.asarray(q, float) - ref).max()
            if not gap <= (JUMP if self._sent is not None else ENABLE_GAP):  # (not `>`: a NaN gap is no jump by that, and a non-finite angle must be told to nothing)
                raise RuntimeError(f"the host's angles jumped {np.degrees(gap):.1f}° (or is not finite) from {what} angles in one tick: told to nothing")
            self._sent = np.asarray(q, float).copy()
        else:
            self._sent = None
        self.machine.send(q, t)
        if self.sent_log is not None:
            self.sent_log.append((t, np.array(q, float)))

    def _look(self, sensor) -> None:
        """The camera's frames in, under the lock, before the tick. A camera that fails is not the host's death: its first fault is
        kept, and a mode that takes frames is put in Hold where the platform stands, so nothing is driven on a view that is gone.
        A frame that breaks the host (a mode's bug) is `_die`'s, as before."""
        for f in sensor.poll():
            self.host.frame(f)
        if sensor.fault is not None and self.sensor_fault is None:
            self.sensor_fault = sensor.fault
            if getattr(self.host.mode, "frame", None) is not None:
                self.host.mode = Hold(self.host.setpoint)
            if self.log is not None:
                self.log.add("camera_fault", why=self.sensor_fault)

    def _die(self, e: Exception) -> None:
        self.failed = f"{type(e).__name__}: {e}"
        if self.log is not None:
            self.log.add("host_died", why=self.failed)
        try:
            self.machine.power("stop")  # braked and holding: never released
        except (ValueError, LinkError):
            pass  # (refused: nothing was running; no answer: the G474's own 250 ms)

    def mark(self) -> tuple[int, int, int]:
        """The counters now (ticks, overruns, skipped): what `since` measures a run's loop by."""
        return self.ticks, self.overruns, self.skipped

    def since(self, m: tuple[int, int, int]) -> dict:
        """The loop since `mark` m: ticks, overruns, skipped, and the lateness (ms) of the ticks run since (the last KEEP of them)."""
        n = min(self.ticks - m[0], KEEP)
        out = {"ticks": self.ticks - m[0], "overruns": self.overruns - m[1], "skipped": self.skipped - m[2]}
        if n <= 0:
            return {**out, "mean_ms": None, "max_ms": None}
        late = self.late[np.arange(self.ticks - n, self.ticks) % KEEP] * 1e3
        return {**out, "mean_ms": float(late.mean()), "max_ms": float(late.max())}

    def recent(self, n: int = 800) -> dict:
        """The last n ticks' lateness (ms): p99 and max, and the overruns so far (the shadow's feed reports the hub's load)."""
        n = min(n, self.ticks, KEEP)
        if n <= 0:
            return {"p99_ms": None, "max_ms": None, "overruns": self.overruns}
        late = self.late[np.arange(self.ticks - n, self.ticks) % KEEP] * 1e3
        return {"p99_ms": float(np.percentile(late, 99)), "max_ms": float(late.max()), "overruns": self.overruns}

    def jitter(self) -> dict:
        """Tick lateness (ms): the median, p99, and max over the last KEEP ticks."""
        n = min(self.ticks, KEEP)
        if n == 0:
            return {"n": 0}
        late = self.late[:n] * 1e3
        return {"n": self.ticks, "p50_ms": float(np.median(late)), "p99_ms": float(np.percentile(late, 99)),
                "max_ms": float(late.max()), "overruns": self.overruns, "skipped": self.skipped}
