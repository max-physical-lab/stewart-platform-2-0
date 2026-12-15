"""Thin Python runner delegating the 800 Hz tick loop to `sp2-daemon` (host/rtclient/)."""

from __future__ import annotations

import contextlib
from dataclasses import replace
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from host.base.rate import HOST_HZ
from host.base.threadguard import guarded
from host.link.linkio import Clock, LinkError
from host.rtclient.conn import RtError
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import TapeSample, Telemetry
from host.session.basicmodes import Hold
from host.session.host import Reading

from .realrun import RealRunner

KEEP, SYNC_HZ, POSE_TTL_S = 8192, 200.0, 0.05


class _RtLoopStats:
    def __init__(self, rate: float) -> None:
        self.rate, self.p50_ms, self.p99_ms, self.max_ms = rate, 0.0, 0.0, 0.0
        self._stall: tuple[float, float] | None = None

    def update(self, snap: Telemetry) -> None:
        self.p50_ms, self.p99_ms, self.max_ms = snap.jitter_p50_ms, snap.jitter_p99_ms, snap.jitter_max_ms
        if snap.jitter_max_ms >= 20.0:
            self._stall = (time.monotonic(), snap.jitter_max_ms)

    def mark(self) -> None:
        pass

    def summary(self) -> dict[str, float]:
        return {"p50_ms": self.p50_ms, "p99_ms": self.p99_ms, "max_ms": self.max_ms, "rate_hz": self.rate}

    window = summary

    def over(self, quiet_s: float, hold_s: float) -> tuple[float, float, str] | None:
        if self._stall is None or (ago := time.monotonic() - self._stall[0]) >= hold_s or self._stall[1] < quiet_s * 1e3:
            return None
        return (self._stall[1], ago, "sp2-daemon")


class RtRunner:
    def __init__(self, host: Any, machine: RtMachine, clock: Clock, rate: float = HOST_HZ, log: Any = None, sensor: Any = None) -> None:
        self.host, self.machine, self.clock, self.rate, self.log, self.sensor = host, machine, clock, float(rate), log, sensor
        self.doubt: Callable[[], None] = lambda: None
        self.sensor_fault: str | None = None
        self.lock = threading.RLock()
        self.ticks = self.overruns = self.skipped = self.trips = self.trips_held = 0
        self.late_by: dict[str, int] = {"lock": 0, "work": 0, "wake": 0}
        self.late, self.idle = np.zeros(KEEP), False
        self.period = self.stalls = _RtLoopStats(self.rate)
        self.failed: str | None = None
        self.tripped: str | None = None
        self.sent_log: Any = None
        self.beat_at: float | None = None
        self._thread: threading.Thread | None = None
        self._held: Any = None
        self._last_cal: tuple[float, ...] | None = None
        self._pending_snap: Telemetry | None = None
        self._stop, self._applied_ticks, self._settle_ok = threading.Event(), -1, 0

    @property
    def next(self) -> float:
        return self.clock.now()

    def attach(self, host: Any) -> None:
        was = self._thread is not None and self._thread.is_alive()
        if was:
            self.stop()
        self.host, self._held = host, None
        self._stop.clear()
        if was:
            self.start()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.machine.telemetry_cb, self.machine.on_tape_cb = self._on_telemetry, self._on_tape
        self._thread = threading.Thread(target=guarded(self._loop, self._died), name="rt-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.machine.telemetry_cb = self.machine.on_tape_cb = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _died(self, e: BaseException) -> None:
        self.failed = f"{type(e).__name__}: {e}"
        if self.log is not None:
            self.log.add("host_died", why=self.failed)
        with contextlib.suppress(ValueError, LinkError):
            self.machine.power("stop")

    def _on_telemetry(self, snap: Telemetry) -> None:
        self.ticks, self.overruns, self.trips = snap.ticks, snap.overruns, snap.trips
        self.period.update(snap)
        if snap.ticks > 0:
            self.late[snap.ticks % KEEP] = snap.jitter_max_ms * 1e-3
        self.tripped = (self.machine.last_trip or "sp2-daemon guard trip") if snap.tripped else (None if snap.state == "on" else self.tripped)
        self._pending_snap = snap

    def _on_tape(self, samples: list[TapeSample]) -> None:
        if (sink := self.sent_log) is not None:
            for s in samples:
                sink.append((s.t_s, np.asarray(s.q_cmd, dtype=float)))

    def _z_geom(self) -> np.ndarray:
        ik, cad = self.host.ik, self.host.cad
        return np.zeros(6) if ik is cad else np.arctan2(np.einsum("ij,ij->i", ik.e1, cad.e2), np.einsum("ij,ij->i", ik.e1, cad.e1))

    def _mirror_host(self) -> None:
        if (snap := self._pending_snap) is None or snap.ticks == self._applied_ticks:
            return
        self._applied_ticks, st, now = snap.ticks, self.machine.to_status(snap), self.clock.now()
        with self.lock:
            self.host.t, self.host.power, self.host.unreachable = now, snap.board_state or "fault", snap.unreachable
            self.host.lost = "the crank angles have no platform pose" if snap.lost_pose else None
            self.host.setpoint = np.asarray(snap.pose, dtype=float)
            z, trim = self._z_geom(), self.host.trim_target()
            self.host.trim = None if trim is None else np.asarray(trim, float).copy()
            self.host.q = np.asarray(snap.q_cmd, dtype=float) - z
            if snap.link_up:
                t_a = np.where(np.isfinite(st.t), now, np.nan)
                q_a = st.q if self.host.trim is None else st.q + self.host.trim
                st_h = replace(st, t=t_a, q=q_a)
                self.host.enc = Reading(t_a.copy(), q_a.copy(), np.zeros(6)) if self.host.enc is None else self.host.enc.update(st_h)
                self.host.sync.theta = 0.0

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.beat_at = time.perf_counter()
            if (err := self.machine.reader_failed) is not None:
                self.failed = err
                break
            self._mirror_host()
            try:
                self._sync_cal_if_changed()
                self._forward_mode()
            except RtError as e:
                self.failed = str(e)
                break
            self._stop.wait(1.0 / SYNC_HZ)

    def _sync_cal_if_changed(self) -> None:
        if (client := self.machine.client) is None or not client.connected:
            return
        with self.lock:
            base, z = self.host.trim_target(), self._z_geom()
            cur = None if (base is None and not np.any(z)) else tuple(float(x) for x in ((np.zeros(6) if base is None else np.asarray(base, float)) + z))
        if cur != self._last_cal:
            client.rpc("set_cal_zero", {"cal": list(cur) if cur is not None else None}, timeout_s=1.0)
            self._last_cal = cur

    def _forward_mode(self) -> None:
        if (client := self.machine.client) is None or not client.connected:
            return
        send_hold, pose_vec = False, None
        with self.lock:
            mode = self.host.mode
            if isinstance(mode, Hold):
                tail = mode.label != "idle" and self.host.power == "on"
                self._settle_ok = (0 if np.abs(self.host.setpoint - mode.target).max() > 0.02 else self._settle_ok + 1) if tail else 12
                if tail and self._settle_ok < 12:
                    self._held, pose_vec = None, [float(x) for x in mode.target]
                elif mode is not self._held:
                    self._held, send_hold = mode, True
            elif self.host.power == "on":
                self._held, self._settle_ok, pose_vec = None, 0, [float(x) for x in mode.pose(self.clock.now(), self.host)]
        client.rpc("hold", timeout_s=1.0) if send_hold else (client.send_pose_target(pose_vec, POSE_TTL_S) if pose_vec is not None else None)

    def mark(self) -> tuple[int, int, int, dict[str, int]]:
        return self.ticks, self.overruns, self.skipped, dict(self.late_by)

    def since(self, m: tuple[int, int, int, dict[str, int]]) -> dict[str, Any]:
        dt, ov, sk = self.ticks - m[0], self.overruns - m[1], self.skipped - m[2]
        lb, (mm, mx) = {k: self.late_by[k] - m[3][k] for k in self.late_by}, (self.period.p50_ms, self.period.max_ms) if dt else (None, None)
        return {"ticks": dt, "overruns": ov, "skipped": sk, "late_by": lb, "mean_ms": mm, "max_ms": mx}

    def jitter(self) -> dict[str, Any]:
        if self.ticks == 0:
            return {"n": 0}
        p = self.period
        return {"n": self.ticks, "p50_ms": p.p50_ms, "p99_ms": p.p99_ms, "max_ms": p.max_ms, "overruns": self.overruns, "skipped": self.skipped}


def make_runner(host: Any, machine: Any, clock: Clock, rate: float = HOST_HZ, log: Any = None) -> RealRunner | RtRunner:
    return RtRunner(host, machine, clock, rate, log) if isinstance(machine, RtMachine) else RealRunner(host, machine, clock, rate, log)
