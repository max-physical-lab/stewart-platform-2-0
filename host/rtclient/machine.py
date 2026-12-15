"""`ServedMachine` adapter backed by `sp2-daemon` over Unix domain socket IPC."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from core import paths
from host.base.rate import HOST_HZ
from host.link import wire
from host.link.calmodel import Calib
from host.link.linkio import Clock, EventLog, LinkError
from host.link.wiremsg import MpwrState, Status
from host.machine.machine import check_enable
from host.machine.silence import HostSilence

from .conn import RtClient, RtDaemonProcess, RtError
from .protocol import TapeSample, Telemetry

_DEFAULT_TTL_S = 0.05


def _calib_to_daemon_config(calib: Calib, link_timeout_s: float | None, q_ref: tuple[float, ...] | None = None) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "addr": list(map(int, calib.legmap)),
        "sign": list(map(int, calib.sign)),
        "turns": list(map(int, calib.turns)),
        "current": list(map(int, calib.current_ma)),
    }
    if calib.expected_fw is not None:
        cfg["expected_fw"] = int(calib.expected_fw)
    if link_timeout_s is not None:
        cfg["link_timeout_s"] = float(link_timeout_s)
    if q_ref is not None:
        cfg["q_ref"] = [None if not np.isfinite(x) else float(x) for x in q_ref]
    return cfg


class RtMachine:
    """`ServedMachine`-compatible handle talking to `sp2-daemon` via `RtClient`."""

    def __init__(
        self,
        device: str,
        calib: Calib,
        binary: Path,
        clock: Clock | None = None,
        log: EventLog | None = None,
        rate_hz: float = HOST_HZ,
        link_timeout: float | None = None,
        rig_path: Path | None = None,
    ) -> None:
        self._device, self._binary, self._rate_hz, self._link_timeout = device, binary, float(rate_hz), link_timeout
        self._rig_path = rig_path if rig_path is not None else (paths.ASSETS / "rig.json")
        self.calib = calib
        self.clock = clock if clock is not None else Clock()
        self.log = log if log is not None else EventLog(None, self.clock, raw=False)
        self.adoptable: frozenset[int] = frozenset()
        self.boot_ref: Callable[[Calib], tuple[float, ...] | None] | None = None
        self.enable_check: Callable[[], None] | None = None
        self.hold_enable: str | None = None
        self.zeros_unverified: str | None = None
        self.zeros_injected: str | None = None
        self.lock_wait, self.silent_reboots = 0.0, 0
        self._proc: RtDaemonProcess | None = None
        self._client: RtClient | None = None
        self._link_lost: str | None = "not opened"
        self._last_trip: str | None = None
        self._on_tape_cb: Callable[[list[TapeSample]], None] | None = None
        self._telemetry_cb: Callable[[Telemetry], None] | None = None
        self._health_buf: list[tuple[float, Any]] = []

    def open(self) -> RtMachine:
        if self._client is not None:
            raise LinkError("RtMachine already open")
        q_ref = self.boot_ref(self.calib) if self.boot_ref is not None else None
        cfg = _calib_to_daemon_config(self.calib, self._link_timeout, q_ref)
        try:
            self._proc = RtDaemonProcess(self._binary, self._device, self._rig_path, cfg, self._rate_hz, self._link_timeout)
            self._client = RtClient(self._proc.sock_path, self._handle_telemetry, self._handle_tape, self._handle_event)
            self._client.rpc("ping", timeout_s=2.0)
            self._link_lost = None
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and self._client.latest_telemetry() is None:
                time.sleep(0.005)
        except BaseException as e:
            self.close(stop=False)
            raise LinkError(f"rtcore open failed: {e}") from e
        return self

    def close(self, stop: bool = True) -> None:
        client, self._client = self._client, None
        proc, self._proc = self._proc, None
        if client is not None:
            for cmd in ("stop", "shutdown") if stop else ("shutdown",):
                if client.connected:
                    with contextlib.suppress(RtError):
                        client.rpc(cmd, timeout_s=0.5)
            client.close()
        if proc is not None:
            proc.close()
        self._link_lost = "closed"

    def _snap(self) -> Telemetry | None:
        return self._client.latest_telemetry() if self._client is not None else None

    @property
    def client(self) -> RtClient | None:
        return self._client

    has_firmware = True
    link = None

    @property
    def reader_failed(self) -> str | None:
        if self._proc is not None and (rc := self._proc.poll()) is not None:
            return f"sp2-daemon exited unexpectedly with code {rc}"
        return self._client.rx_error if self._client is not None else None

    @property
    def lost(self) -> str | None:
        snap = self._snap()
        return (self._link_lost or "waiting for telemetry") if snap is None else (None if snap.link_up else (self._link_lost or "link down"))

    @property
    def qok(self) -> int:
        return snap.qok if (snap := self._snap()) is not None else 0

    @property
    def expect(self) -> int:
        return int(wire.config_crc(self.calib.legmap, self.calib.sign, self.calib.turns, self.calib.current_ma))

    @property
    def msg(self) -> wire.StatusMsg | None:
        snap = self._snap()
        if snap is None or not snap.link_up:
            return None
        return wire.StatusMsg(snap.ticks & 0xFFFF, self._to_status(snap), 0, self.expect, snap.ticks & 0xFFFF, 0, snap.qok)

    @property
    def stats(self) -> dict[str, Any]:
        snap = self._client.latest_telemetry() if self._client is not None else None
        if snap is None:
            return {"rtcore": True, "ticks": 0, "overruns": 0, "trips": 0}
        return {
            "rtcore": True,
            "ticks": snap.ticks,
            "overruns": snap.overruns,
            "trips": snap.trips,
            "jitter_p50_ms": snap.jitter_p50_ms,
            "jitter_p99_ms": snap.jitter_p99_ms,
            "jitter_max_ms": snap.jitter_max_ms,
        }

    def holds(self, cfg: int) -> bool:
        return self.lost is None and cfg == self.expect

    def hear(self, meter: object) -> None:
        del meter  # (the ESP latency stamps are not carried by the daemon yet: Phase 5)

    def set_tape_sink(self, cb: Callable[[list[TapeSample]], None] | None) -> None:
        self._on_tape_cb = cb

    def set_telemetry_sink(self, cb: Callable[[Telemetry], None] | None) -> None:
        self._telemetry_cb = cb

    def status(self) -> Status:
        snap = self._client.latest_telemetry() if self._client is not None else None
        if snap is None:
            return Status(np.full(6, np.nan), np.full(6, np.nan), "fault", ("off",) * 6, self._link_lost or "no telemetry", False, float("nan"), float("nan"))
        return self._to_status(snap)

    def _to_status(self, snap: Telemetry) -> Status:
        board_st = snap.board_state or ("fault" if not snap.link_up else "off")
        drive_st = "on" if board_st == "on" else "off"
        t_arr, q_arr = np.full(6, snap.t_s, dtype=float), np.asarray(snap.q_read, dtype=float)
        for i in range(6):
            if not (snap.qok >> i & 1):
                t_arr[i] = q_arr[i] = float("nan")
        fault = self._last_trip if snap.tripped else (None if snap.link_up else (self._link_lost or "link down"))
        return Status(t_arr, q_arr, board_st, (drive_st,) * 6, fault, board_st == "fault", snap.t_s, 0.0)

    def send(self, q: np.ndarray, t: float | None = None) -> None:
        del t
        self._require_client().send_crank_target([float(x) for x in q], _DEFAULT_TTL_S)

    def power(self, action: str, leg: int | None = None) -> None:
        if action == "enable":
            check_enable(self)
        params: dict[str, Any] = {"action": action} if leg is None else {"action": action, "leg": int(leg)}
        try:
            self._require_client().rpc("power", params, timeout_s=2.0)
        except RtError as e:
            raise ValueError(str(e)) from e

    def motor_power(self, level: int) -> MpwrState:
        try:
            self._require_client().rpc("mpwr", {"level": int(level)}, timeout_s=2.0)
        except RtError as e:
            raise ValueError(str(e)) from e
        return MpwrState(seq=0, on=bool(level), ms=0, dwell_ms=0)

    def motor_supply(self) -> str | None:
        return None

    def host_silence(self) -> HostSilence | None:
        return None

    def health(self) -> list[tuple[float, Any]]:
        return list(self._health_buf)

    def _require_client(self) -> RtClient:
        if self._client is None or not self._client.connected:
            raise LinkError("sp2-daemon IPC not connected")
        return self._client

    def _handle_telemetry(self, snap: Telemetry) -> None:
        if snap.link_up:
            self._link_lost = None
        if self._telemetry_cb is not None:
            self._telemetry_cb(snap)

    def _handle_tape(self, samples: list[TapeSample]) -> None:
        if self._on_tape_cb is not None:
            self._on_tape_cb(samples)

    def _handle_event(self, ev: dict[str, Any]) -> None:
        kind, reason = ev.get("event"), str(ev.get("reason", ""))
        if kind == "link_state":
            up = bool(ev.get("up", False))
            self._link_lost = None if up else (reason or "link down")
            self.log.add("rt_link_state", up=up, reason=reason)
        elif kind == "trip":
            self._last_trip = reason or "guard trip"
            self.log.add("rt_trip", reason=self._last_trip)
        elif kind == "fatal":
            self._link_lost = reason or "fatal"
            self.log.add("rt_fatal", reason=self._link_lost)
