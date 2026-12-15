"""Thin Python runner delegating the 800 Hz tick loop to `sp2-daemon` (host/rtclient/): it mirrors the daemon's telemetry into the Host and forwards the Host's mode.

A Hold is the daemon's own hold; every other mode is sampled at SYNC_HZ and sent as a pose target with a short TTL (a lapsed stream falls back to Hold in the daemon).
Not yet carried over (Phase 5): the stream smoothing a 120 Hz pose needs on the daemon side, and the camera-driven Balance state (host.enc)."""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from host.base.rate import HOST_HZ
from host.link.linkio import Clock

from host.rtclient.conn import RtError
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import TapeSample, Telemetry
from host.session.basicmodes import Hold

from .realrun import RealRunner

KEEP, SYNC_HZ, POSE_TTL_S = 8192, 120.0, 0.05


class _RtLoopStats:
    def __init__(self, rate: float) -> None:
        self.rate = rate
        self.p50_ms = self.p99_ms = self.max_ms = 0.0

    def update(self, snap: Telemetry) -> None:
        self.p50_ms, self.p99_ms, self.max_ms = snap.jitter_p50_ms, snap.jitter_p99_ms, snap.jitter_max_ms

    def summary(self) -> dict[str, float]:
        return {"p50_ms": self.p50_ms, "p99_ms": self.p99_ms, "max_ms": self.max_ms, "rate_hz": self.rate}


class RtRunner:
    """Drop-in supervisor matching `RealRunner`'s interface over `sp2-daemon`."""

    def __init__(self, host: Any, machine: RtMachine, clock: Clock, rate: float = HOST_HZ, log: Any = None, sensor: Any = None) -> None:
        self.host, self.machine, self.clock, self.rate, self.log, self.sensor = host, machine, clock, float(rate), log, sensor
        self.doubt: Callable[[], None] = lambda: None
        self.sensor_fault: str | None = None
        self.lock = threading.RLock()
        self.ticks = self.overruns = self.skipped = self.trips = self.trips_held = 0
        self.late_by: dict[str, int] = {"lock": 0, "work": 0, "wake": 0}
        self.late = np.zeros(KEEP)
        self.idle = False
        self.period = _RtLoopStats(self.rate)
        self.failed: str | None = None
        self.tripped: str | None = None
        self.sent_log: Any = None
        self.beat_at: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._held: object | None = None
        self._last_cal: tuple[float, ...] | None = None

    def attach(self, host: Any) -> None:
        running = self._thread is not None and self._thread.is_alive()
        if running:
            self.stop()
        self.host, self._held = host, None
        self._stop.clear()
        if running:
            self.start()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.machine.set_telemetry_sink(self._on_telemetry)
        self.machine.set_tape_sink(self._on_tape)
        self._sync_cal_if_changed()
        self._thread = threading.Thread(target=self._loop, name="rt-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.machine.set_telemetry_sink(None)
        self.machine.set_tape_sink(None)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _on_telemetry(self, snap: Telemetry) -> None:
        self.ticks, self.overruns, self.trips = snap.ticks, snap.overruns, snap.trips
        self.period.update(snap)
        if snap.ticks > 0:
            self.late[snap.ticks % KEEP] = snap.jitter_max_ms * 1e-3
        if snap.tripped and self.tripped is None:
            self.tripped = "sp2-daemon guard trip"
        elif snap.state == "on" and not snap.tripped:
            self.tripped = None
        with self.lock:
            self.host.power = snap.board_state or "fault"
            self.host.lost = "the crank angles have no platform pose" if snap.lost_pose else None
            self.host.setpoint = np.asarray(snap.pose, dtype=float)
            self.host.q = np.asarray(snap.q_cmd, dtype=float)

    def _on_tape(self, samples: list[TapeSample]) -> None:
        if (sink := self.sent_log) is not None:
            for s in samples:
                sink.append((s.t_s, np.asarray(s.q_cmd, dtype=float)))

    def _loop(self) -> None:
        period = 1.0 / SYNC_HZ
        while not self._stop.is_set():
            self.beat_at = time.perf_counter()
            if (err := self.machine.reader_failed) is not None:
                self.failed = err
                break
            try:
                self._sync_cal_if_changed()
                self._forward_mode()
            except RtError as e:
                self.failed = str(e)
                break
            self._stop.wait(period)

    def _sync_cal_if_changed(self) -> None:
        client = self.machine.client
        if client is None or not client.connected:
            return
        cal = self.host.cal
        cur = None if cal is None else tuple(float(x) for x in cal)
        if cur != self._last_cal:
            with contextlib.suppress(RtError):
                client.rpc("set_cal_zero", {"cal": list(cur) if cur is not None else None}, timeout_s=1.0)
                self._last_cal = cur

    def _forward_mode(self) -> None:
        client = self.machine.client
        if client is None or not client.connected:
            return
        with self.lock:
            mode = self.host.mode
            if isinstance(mode, Hold):
                if mode is not self._held:
                    self._held = mode
                    client.rpc("hold", timeout_s=1.0)
                return
            self._held = None
            pose = mode.pose(self.clock.now(), self.host)
        client.send_pose_target([float(x) for x in pose], POSE_TTL_S)

    def mark(self) -> tuple[int, int, int, dict[str, int]]:
        return self.ticks, self.overruns, self.skipped, dict(self.late_by)

    def since(self, m: tuple[int, int, int, dict[str, int]]) -> dict[str, Any]:
        return {
            "ticks": self.ticks - m[0],
            "overruns": self.overruns - m[1],
            "skipped": self.skipped - m[2],
            "late_by": {k: self.late_by[k] - m[3][k] for k in self.late_by},
            "mean_ms": self.period.p50_ms if self.ticks > m[0] else None,
            "max_ms": self.period.max_ms if self.ticks > m[0] else None,
        }

    def jitter(self) -> dict[str, Any]:
        return (
            {"n": 0}
            if self.ticks == 0
            else {
                "n": self.ticks,
                "p50_ms": self.period.p50_ms,
                "p99_ms": self.period.p99_ms,
                "max_ms": self.period.max_ms,
                "overruns": self.overruns,
                "skipped": self.skipped,
            }
        )


def make_runner(host: Any, machine: Any, clock: Clock, rate: float = HOST_HZ, log: Any = None) -> RealRunner | RtRunner:
    """The session's tick runner: the daemon's thin runner for a machine behind `sp2-daemon` (SP2_RTCORE), else the Python tick loop."""
    return RtRunner(host, machine, clock, rate, log) if isinstance(machine, RtMachine) else RealRunner(host, machine, clock, rate, log)
