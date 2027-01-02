"""Thin runner delegating the 800 Hz tick loop to `sp2-daemon` (host/rtclient/), and how late the daemon's ticks ran (`LoopStats`)."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from control.estimator import HISTORY
from host.base.clock import Clock
from host.base.fwcfg import const
from host.base.linkvocab import LinkError
from host.base.rate import HOST_HZ
from hwc.serve.machine.threadguard import guarded
from host.rtclient.daemonmachine import silence_s
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import TapeSample, Telemetry
from host.rtclient.rises import Rises
from host.session import heard
from host.session.host import Reading

from .orders import Orders
from .realsensor import poll_sensor

SYNC_HZ = 200.0
Counters = tuple[int, int]  # RtRunner.mark: ticks, overruns
_USB_QUIET_MS = const("USB_QUIET") * 1e3


class LoopStats:
    """How late the daemon's 800 Hz ticks ran, as its telemetry says, and the last stall among them (`RtRunner.period`, `RtRunner.stalls`)."""

    def __init__(self) -> None:
        self.p50_ms = 0.0
        self.p99_ms = 0.0
        self.max_ms = 0.0
        self._stall: tuple[float, float] | None = None

    def update(self, snap: Telemetry) -> None:
        self.p50_ms, self.p99_ms, self.max_ms = snap.jitter_p50_ms, snap.jitter_p99_ms, snap.jitter_max_ms
        if snap.jitter_max_ms >= _USB_QUIET_MS:
            self._stall = (time.monotonic(), snap.jitter_max_ms)

    def over(self, quiet_s: float, hold_s: float) -> tuple[float, float, str] | None:
        stall = self._stall
        if stall is None:
            return None
        at, ms = stall
        ago = time.monotonic() - at
        if ago >= hold_s or ms < quiet_s * 1e3:
            return None
        return (ms, ago, "sp2-daemon")


class RtRunner:
    failed: str | None = None
    tripped: str | None = None
    sent_log: Any = None
    _tape_rec: Any = None
    _tape_over: Callable[[Counters], None] | None = None  # told when the tap leaves `_tape_rec` (set_recording)
    beat_at: float | None = None
    # the loop thread (rt-sync): public, the name tests/test_real_safety.py `ticking` reads (#1527)
    thread: threading.Thread | None = None
    _pending_snap: Telemetry | None = None

    def __init__(
        self, host: Any, machine: RtMachine, clock: Clock, rate: float = HOST_HZ, log: Any = None, sensor: Any = None
    ) -> None:
        self.host: Any = host  # (the platform's Host: a test runs the runner on a stub)
        self.machine = machine
        # Replaced by StopAdmission.bind when served; an unattached runner has no pending Stop.
        self.stop_pending: Callable[[], bool] = lambda: False
        self.clock = clock
        self.rate = float(rate)
        self.log = log
        self.sensor = sensor
        self.doubt: Callable[[str, bool], None] = lambda why, rotation: (
            None
        )  # the rising edge of a daemon guard trip (#1282): the keeper doubts the pose
        self.lock, self._rec_lock, self.period = threading.RLock(), threading.Lock(), LoopStats()
        self.stalls = self.period
        self.ticks = self.overruns = self.trips = self.trips_held = 0
        # the daemon's ticks as its tape brought them (each sample, timed or not): what mark/since count (#1528)
        self.tape_ticks = 0
        self._stop = threading.Event()
        self._applied_ticks = -1
        self._applied_at: float | None = None
        # the ticks heard of and not in the host's history yet (host time s, setpoint), under _rec_lock: more than the history keeps is of no use
        self._heard: deque[tuple[float, Sequence[float]]] = deque(maxlen=math.ceil(HISTORY * self.rate))
        self._rises = Rises()
        self.orders = Orders(self)  # what the daemon is told, and the host's mode with it

    def set_recording(
        self, sent_log: Any, tape_rec: Any = None, over: Callable[[Counters], None] | None = None
    ) -> Counters:
        """Switch the tap, and the counters (`mark`) at the switch: taken under the lock on_tape counts and records under, so a recording's
        count and its tape cover the same batches (#1528). Not runner.lock: on_tape runs on the IPC reader thread, which also delivers the
        replies a runner.lock holder may wait on (job 34783: on_tape under runner.lock timed out a `power` RPC in 2 of 3 runs). That thread
        waits for no runner.lock either, so a recording that follows another at once takes the tap from it in this one call: `over` of the one
        that leaves is told the counters the next one begins at, and no batch comes between (#1959)."""
        with self._rec_lock:
            left, self._tape_over = self._tape_over, over
            self.sent_log, self._tape_rec = sent_log, tape_rec
            at = self._counters()
        if left is not None:
            left(at)
        return at

    @property
    def next(self) -> float:
        return self.clock.now()

    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self._stop.clear()
        self.machine.telemetry_cb, self.machine.on_tape_cb = self.on_telemetry, self.on_tape
        with self.lock:
            self.orders.hold(None)  # (a start needs to know since when the daemon holds: `held_since`)
        self.thread = threading.Thread(target=guarded(self._loop, self._died), name="rt-sync", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.machine.telemetry_cb = self.machine.on_tape_cb = None
        if (th := self.thread) is not None:
            th.join(timeout=2.0)
            self.thread = None

    def _died(self, e: BaseException) -> None:
        why = f"{type(e).__name__}: {e}"
        if self.log is not None:
            self.log.add("host_died", why=why)  # first: the row stands even if the stop below blocks
        # Dead from now (powerrules refuses Enable on it), but the stop's outcome is not known yet: it can block up to the RPC timeout, and
        # reallive ends the session on the first `failed` it reads, so the text says the stop is under way, never that it was taken.
        self.failed = f"{why} (telling the drives to stop)"
        try:
            self.machine.power("stop")
        except Exception as err:  # noqa: BLE001 — a death handler must always finish: any failure of its stop is the stop_failed row
            # A stop that cannot reach the daemon (most often it is the daemon that died) is not swallowed: it is the stop row of the
            # stop-row design (b9553354a, host/rtclient/daemonmachine.py `_close_stop`) with this cause, and `failed` says so, so nothing reads
            # "its drives were told stop" (reallive.py) when they were not. What holds the drives then: the board's host-quiet hold.
            # RtMachine.power's own failures are ValueError (a refusal) and LinkError (no daemon, a send or reply that failed); anything
            # else is a bug on that path, and it still ends here, with its type, rather than escaping with `failed` left "under way".
            failure = f"{type(err).__name__}: {err}"
            unsent = (
                f"the host's stop did not reach sp2-daemon ({failure})"
                if isinstance(err, (ValueError, LinkError))
                else f"the host's stop failed before its outcome was known ({failure})"
            ) + "; the board's host-quiet hold is the backstop"
            self.failed = f"{why} ({unsent})"
            if self.log is not None:
                self.log.add("stop_failed", cause="host_died", why=unsent)
        else:
            self.failed = why

    def on_telemetry(self, snap: Telemetry) -> None:
        # A frame can be replaced before it is read, so the edge is the count as well as the flag; the kind is known only when this is the one new trip.
        rising = snap.tripped and (self.tripped is None or snap.trips != self.trips)
        rotation = snap.rotation_trip and snap.trips == self.trips + 1
        self.ticks = snap.ticks
        self.overruns = snap.overruns
        self.trips = snap.trips
        self._pending_snap = snap
        self.period.update(snap)
        self.tripped = (
            (self.machine.last_trip or "sp2-daemon guard trip")
            if snap.tripped
            else (None if snap.state == "on" else self.tripped)
        )
        if rising:
            self.doubt(
                self.tripped or "sp2-daemon guard trip", rotation
            )  # (once per trip: the trip stays latched in the telemetry)

    def on_tape(self, samples: list[TapeSample]) -> None:
        timed = self.machine.timed(
            samples
        )  # (each tick at its host time on the link clock; one with none is counted, not kept: #1327)
        with self._rec_lock:
            self.tape_ticks += len(samples)  # (each tick the tape brought, kept or not: what mark counts, #1528)
            self._heard.extend((t, s.pose) for t, s in timed)
            if (sink := self.sent_log) is not None:
                for t, s in timed:
                    sink.append((t, np.asarray(s.q_cmd, dtype=float)))
            if (rec := self._tape_rec) is not None:
                # each drive's read time (G474 s) and the clock fit that maps it (the daemon's, as mirror_host keeps it), as the tape keeps them
                # tape keeps them (#1327: every read was stamped with its STATUS's arrival, θ 0)
                nan, theta = float("nan"), self.host.sync.theta
                for t, s in timed:
                    ok = [(s.qok >> i) & 1 for i in range(len(s.q_read))]
                    st_t = [t_i if k else nan for t_i, k in zip(s.t_read, ok, strict=True)]
                    q_r = [q_i if k else nan for q_i, k in zip(s.q_read, ok, strict=True)]
                    rec.record_tick(t, theta, s.q_cmd, s.pose, st_t, q_r, s.aim_age_ms)

    def z_geom(self) -> np.ndarray:
        ik, cad = self.host.ik, self.host.cad
        return (
            np.zeros(6)
            if ik is cad
            else np.arctan2(np.einsum("ij,ij->i", ik.e1, cad.e2), np.einsum("ij,ij->i", ik.e1, cad.e1))
        )

    def mirror_host(self) -> None:
        """Mirror what the daemon has said since into the host (the runner loop's step): the latest telemetry, once, and the ticks the tape brought."""
        if (snap := self._pending_snap) is not None and snap.ticks != self._applied_ticks:
            self._mirror_snap(snap)
        elif (why := self.machine.silent) is not None and self.host.power != "fault":
            with self.lock:
                self.host.power = "fault"  # as a frame with the link down has it: what drives is over (#2003)
            if self.log is not None:
                self.log.add("daemon_silent", why=why)
        self._mirror_tape()

    def fresh(self, now: float) -> bool:
        """A frame waiting on the reader cannot refresh what a mode actually sees."""
        return self._applied_at is None or now - self._applied_at <= silence_s(self.rate)

    def _mirror_snap(self, snap: Telemetry) -> None:
        self._applied_ticks, st, now = snap.ticks, self.machine.to_status(snap), self.clock.now()
        ts = self.machine.host_time(snap.link_s)  # (NaN: no link time; the setpoint history keeps only timed ticks)
        with self.lock:
            self._applied_at = ts
            self.host.t, self.host.power, self.host.unreachable = now, snap.board_state or "fault", snap.unreachable
            self.host.lost = "the crank angles have no platform pose" if snap.lost_pose else None
            if (
                snap.engine is not None
            ):  # the holds the engine re-aimed where it found the machine (sp2-core `follow_truth`), the frame's count (#1540)
                self.host.resynced = snap.engine["resynced"]
            self.host.freeze.value = (
                snap.trim_frozen
            )  # the daemon's TrimState is the freeze's one owner; the host only reads it back (#1678)
            if snap.trim_drops > self.host.trim_dropped and self.log is not None:
                self.log.add("trim_dropped", drops=snap.trim_drops)
            self.host.trim_dropped = snap.trim_drops
            self.host.setpoint = np.asarray(snap.pose, dtype=float)
            if not math.isfinite(ts):
                # no host time for this tick, while the daemon may still move the setpoint: a history left standing would be read as now
                # (stop_mode's brake from its last two ticks, a jump back to them). None is kept, so a stop holds the setpoint (#1327)
                self.host.ticks.clear()
            else:
                heard.hear(self.host.ticks, [(ts, snap.pose)], 1 / self.rate)
            z, trim = self.z_geom(), self.host.trim_target()
            self.host.trim = None if trim is None else np.asarray(trim, float).copy()
            self.host.q = np.asarray(snap.q_cmd, dtype=float) - z
            if snap.link_up:
                q_a = st.q if self.host.trim is None else st.q + self.host.trim
                self.host.enc = (
                    Reading.first(st.t, q_a) if self.host.enc is None else self.host.enc.update(replace(st, q=q_a))
                )  # (each drive's own G474 read time, #1327)
                self.host.sync.theta = self.machine.theta(snap)

    def _mirror_tape(self) -> None:
        with self._rec_lock:
            new = list(self._heard)
            self._heard.clear()
        if new and (self._applied_at is None or math.isfinite(self._applied_at)):
            with self.lock:
                heard.hear(self.host.ticks, new, 1 / self.rate)

    def _loop(self) -> None:
        due: float | None = None
        period = 1 / self.rate
        while not self._stop.is_set():
            self.beat_at = time.perf_counter()
            # Every end of this loop but a stop is the host's death: it raises into `_died` (the thread guard), which logs `host_died` and tells
            # the drives to stop. `failed` set means
            # that (reallive.py reads it as "the host died, its drives were told stop").
            if (err := self.machine.reader_failed) is not None:
                raise RuntimeError(err)
            start = self.clock.now()
            self.mirror_host()
            if (sensor := self.sensor) is not None:
                with self.lock:
                    poll_sensor(self, sensor)
                if self.log is not None:
                    age = self.host.unposed_s
                    row = {"age_ms": None if age is None else round(age * 1e3, 1)}
                    self._rises.say(self.log, "frames_unposed", self.host.unposed, self.clock.now(), **row)
            with self.lock:
                mode = self.host.mode
                if mode is None or mode.frame is None:
                    due = None
                elif due is None:
                    due = start
                now = self.clock.now()
                if due is None or now >= due:
                    self.orders.step()
                    if due is not None:
                        # The send owns its nearest beat. Skip past it even if the work took several beats.
                        now = self.clock.now()
                        due += (1 + math.floor((now - due) / period + 0.5)) * period
            # The emulator can speed up again during a wait.
            wait = 1 / SYNC_HZ
            if due is not None:
                wait = min(wait, self.clock.wall(due - now))
            self._stop.wait(wait)

    def mark(self) -> Counters:
        """The counters a run's `since` takes its share from. Its ticks are the tape's (#1528), not the telemetry snapshot's: the
        snapshot comes on a stream of its own, so a span marked on it was up to 11 ticks off the tape it recorded (job 34778). The
        tape's ticks count each sample received and each the daemon dropped (`tape_dropped`), so a tick lost to the tape still
        shows as a tick its recording lacks."""
        with self._rec_lock:
            return self._counters()

    def _counters(self) -> Counters:
        # (the daemon's rt_loop rebases its grid after a late wake and counts each wake a period late as an overrun: no tick is never run)
        return self.tape_ticks + self.machine.tape_dropped, self.overruns

    def since(self, m: Counters, to: Counters | None = None) -> dict[str, Any]:
        """The ticks and overruns since `m` (mark()), up to `to` (None: now). `mean_ms` and `max_ms` are NOT the span's: they are the
        daemon's jitter over its last 512 ticks as of the last telemetry received, `mean_ms` its p50 (the key name is kept: tape meta
        readers use it), `max_ms` its max; both None when the span had no tick."""
        now = self.mark() if to is None else to
        dt, ov = now[0] - m[0], now[1] - m[1]
        mm, mx = (self.period.p50_ms, self.period.max_ms) if dt else (None, None)
        return {"ticks": dt, "overruns": ov, "mean_ms": mm, "max_ms": mx}

    def jitter(self) -> dict[str, Any]:
        if self.ticks == 0:
            return {"n": 0}
        p = self.period
        return {
            "n": self.ticks,
            "p50_ms": p.p50_ms,
            "p99_ms": p.p99_ms,
            "max_ms": p.max_ms,
            "overruns": self.overruns,
        }
