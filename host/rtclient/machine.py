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
from host.machine.machine import check_enable, enable_refusal, zeros_refusal
from host.machine.silence import HostSilence

from .conn import RtClient, RtDaemonProcess, RtError, RtRpcRefused
from .protocol import TapeSample, Telemetry

_DEFAULT_TTL_S = 0.05


def _calib_to_daemon_config(calib: Calib, link_timeout_s: float | None, q_ref: tuple[float | None, ...] | None = None) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "addr": [*map(int, calib.legmap)],
        "sign": [*map(int, calib.sign)],
        "turns": [*map(int, calib.turns)],
        "current": [*map(int, calib.current_ma)],
    }
    if calib.expected_fw is not None:
        cfg["expected_fw"] = int(calib.expected_fw)
    if link_timeout_s is not None:
        cfg["link_timeout_s"] = float(link_timeout_s)
    if q_ref is not None:
        cfg["q_ref"] = [None if (x is None or not np.isfinite(x)) else float(x) for x in q_ref]
    return cfg


class RtMachine:
    has_firmware = True
    link = None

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
        self._rig_path = rig_path or (paths.ASSETS / "rig.json")
        self.calib = calib
        self.clock = clock or Clock()
        self.log = log or EventLog(None, self.clock, raw=False)
        self.adoptable: frozenset[int] = frozenset()
        self.boot_ref: Callable[[Calib], tuple[float | None, ...] | None] | None = None
        self.enable_check: Callable[[], None] | None = None
        self.hold_enable: str | None = None
        self.zeros_unverified: str | None = None
        self.zeros_injected: str | None = None
        self.last_trip: str | None = None
        self.lock_wait, self.silent_reboots, self.rx, self.jumps, self.driven_jumps = 0.0, 0, 0.0, 0, (0,) * 6
        self._proc: RtDaemonProcess | None = None
        self._client: RtClient | None = None
        self._link_lost: str | None = "not opened"
        self._motor_supply: str | None = None
        self.on_tape_cb: Callable[[list[TapeSample]], None] | None = None
        self.telemetry_cb: Callable[[Telemetry], None] | None = None

    def open(self) -> RtMachine:
        if self._client is not None:
            raise LinkError("RtMachine already open")
        cfg = _calib_to_daemon_config(self.calib, self._link_timeout, self.boot_ref(self.calib) if self.boot_ref is not None else None)
        try:
            self._proc = RtDaemonProcess(self._binary, self._device, self._rig_path, cfg, self._rate_hz, self._link_timeout)
            self._client = RtClient(self._proc.sock_path, self._handle_telemetry, self._handle_tape, self._handle_event)
            self._client.rpc("ping", timeout_s=2.0)
            self._link_lost, deadline = None, time.monotonic() + 3.0
            while time.monotonic() < deadline and self._snap() is None:
                if (why := self.reader_failed) is not None:
                    raise LinkError(why)
                time.sleep(0.005)
        except BaseException as e:
            self.close(stop=False)
            raise LinkError(f"rtcore open failed: {e}") from e
        return self

    def close(self, stop: bool = True) -> None:
        client, self._client, proc, self._proc = self._client, None, self._proc, None
        if client is not None:
            for cmd in ("stop", "shutdown") if stop else ("shutdown",):
                with contextlib.suppress(RtError):
                    if client.connected:
                        client.rpc(cmd, timeout_s=0.5)
            client.close()
        if proc is not None:
            proc.close()
        self._link_lost, self._motor_supply = "closed", None
        self.log.close()

    def _snap(self) -> Telemetry | None:
        if self._client is None or not self._client.connected or (self._proc is not None and self._proc.poll() is not None):
            return None
        return self._client.latest_telemetry()

    @property
    def client(self) -> RtClient | None:
        return self._client

    @property
    def reader_failed(self) -> str | None:
        if self._proc is not None and (rc := self._proc.poll()) is not None:
            return f"sp2-daemon exited unexpectedly with code {rc}"
        return self._client.rx_error if self._client is not None else None

    @property
    def lost(self) -> str | None:
        snap = self._snap()
        return (self.reader_failed or self._link_lost or "IPC disconnected") if snap is None else (None if snap.link_up else (self._link_lost or "link down"))

    @property
    def qok(self) -> int:
        return snap.qok if (snap := self._snap()) is not None else 0

    @property
    def expect(self) -> int:
        return int(wire.config_crc(self.calib.legmap, self.calib.sign, self.calib.turns, self.calib.current_ma))

    @property
    def msg(self) -> wire.StatusMsg | None:
        s = self._snap()
        return None if (s is None or not s.link_up) else wire.StatusMsg(s.ticks & 0xFFFF, self.to_status(s), 0, self.expect, s.ticks & 0xFFFF, 0, s.qok)

    @property
    def stats(self) -> dict[str, Any]:
        if (s := self._snap()) is None:
            return {"rtcore": True, "ticks": 0, "overruns": 0, "trips": 0}
        return {
            "rtcore": True,
            "ticks": s.ticks,
            "overruns": s.overruns,
            "trips": s.trips,
            "jitter_p50_ms": s.jitter_p50_ms,
            "jitter_p99_ms": s.jitter_p99_ms,
            "jitter_max_ms": s.jitter_max_ms,
        }

    def holds(self, cfg: int) -> bool:
        return self.lost is None and cfg == self.expect

    def hear(self, meter: object) -> None:
        del meter

    def status(self) -> Status:
        if (s := self._snap()) is None:
            return Status(np.full(6, np.nan), np.full(6, np.nan), "fault", ("off",) * 6, self.lost or "no telemetry", False, float("nan"), float("nan"))
        return self.to_status(s)

    def to_status(self, snap: Telemetry) -> Status:
        board_st = snap.board_state or ("fault" if not snap.link_up else "off")
        valid = np.array([(snap.qok >> i) & 1 for i in range(6)], dtype=bool)
        t_arr, q_arr = np.where(valid, snap.t_s, np.nan), np.where(valid, snap.q_read, np.nan)
        fault = self.last_trip if snap.tripped else (None if snap.link_up else (self._link_lost or "link down"))
        return Status(t_arr, q_arr, board_st, snap.drives, fault, snap.clearable and snap.link_up, snap.t_s, 0.0)

    def send(self, q: np.ndarray, t: float | None = None) -> None:
        del t
        self._require_client().send_crank_target([float(x) for x in q], _DEFAULT_TTL_S)

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        try:
            return self._require_client().rpc(cmd, params, timeout_s=2.0)
        except RtRpcRefused as e:
            raise ValueError(str(e)) from e
        except RtError as e:
            raise LinkError(str(e)) from e

    def power(self, action: str, leg: int | None = None) -> None:
        if action == "enable":
            check_enable(self)
            if why := zeros_refusal(self.zeros_unverified, self.zeros_injected):
                raise ValueError(f"enable: {why}")
            if why := enable_refusal(self.qok, None):
                raise ValueError(why)
        self._call_rpc("stop") if (action == "stop" and leg is None) else self._call_rpc(
            "power", {"action": action} if leg is None else {"action": action, "leg": int(leg)}
        )

    def _kv(self, cmd: str, params: dict[str, Any]) -> dict[str, str]:
        return dict(tok.split("=", 1) for tok in self._call_rpc(cmd, params).split() if "=" in tok)

    def light(self, level: int) -> wire.LightState:
        return wire.LightState(level=int(self._kv("light", {"level": int(level)}).get("level", "0")), seq=0)

    def fan(self, level: int) -> wire.FanState:
        f = self._kv("fan", {"level": int(level)})
        return wire.FanState(int(f.get("level", "0")), int(f.get("pm", "0")), int(f.get("duty", "0")), f.get("kick") == "true", 0)

    def motor_power(self, level: int) -> MpwrState:
        f = self._kv("mpwr", {"level": int(level)})
        st = MpwrState(on=f.get("on") == "true", ms=int(f.get("ms", "0")), dwell_ms=int(f.get("dwell_ms", "0")), seq=0)
        self._motor_supply = "on" if st.on else "off"
        return st

    def motor_supply(self) -> str | None:
        return self._motor_supply

    def host_silence(self) -> HostSilence | None:
        return None

    def health(self) -> list[tuple[float, Any]]:
        return []

    def _require_client(self) -> RtClient:
        if self._client is None or not self._client.connected:
            raise LinkError("sp2-daemon IPC not connected")
        return self._client

    def _handle_telemetry(self, snap: Telemetry) -> None:
        if snap.link_up:
            self._link_lost, self.rx = None, self.clock.now()
        if self.telemetry_cb is not None:
            self.telemetry_cb(snap)

    def _handle_tape(self, samples: list[TapeSample]) -> None:
        if self.on_tape_cb is not None:
            self.on_tape_cb(samples)

    def _handle_event(self, ev: dict[str, Any]) -> None:
        kind, reason = ev.get("event"), str(ev.get("reason", ""))
        if kind == "link_state":
            up = bool(ev.get("up", False))
            self._link_lost, self._motor_supply = (None, self._motor_supply) if up else (reason or "link down", None)
            self.log.add("rt_link_state", up=up, reason=reason)
        elif kind == "motor_supply":
            self._motor_supply = "on" if ev.get("on") else "off"
        elif kind in ("trip", "fatal"):
            msg = reason or ("guard trip" if kind == "trip" else "fatal")
            setattr(self, "last_trip" if kind == "trip" else "_link_lost", msg)
            self.log.add(f"rt_{kind}", reason=msg)
