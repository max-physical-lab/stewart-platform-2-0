"""`ServedMachine` adapter backed by `sp2-daemon` over Unix domain socket IPC."""

from __future__ import annotations

import contextlib
from collections import deque
from dataclasses import replace
import threading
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
from host.machine.realmachine import DiagRefused
from host.machine.silence import HostSilence

from .conn import RtClient, RtDaemonProcess, RtError, RtRpcRefused
from .protocol import TapeSample, Telemetry

_DEFAULT_TTL_S = 0.05


def _cfg_patch(calib: Calib, q_ref: tuple[float | None, ...] | None = None) -> dict[str, Any]:
    return {
        "addr": [*map(int, calib.legmap)],
        "sign": [*map(int, calib.sign)],
        "turns": [*map(int, calib.turns)],
        "current": [*map(int, calib.current_ma)],
        "q_ref": None if q_ref is None else [None if (x is None or not np.isfinite(x)) else float(x) for x in q_ref],
    }


def _calib_to_daemon_config(
    calib: Calib, link_timeout_s: float | None, q_ref: tuple[float | None, ...] | None = None, adoptable: frozenset[int] = frozenset()
) -> dict[str, Any]:
    cfg = _cfg_patch(calib, q_ref)
    if calib.expected_fw is not None:
        cfg["expected_fw"] = int(calib.expected_fw)
    if link_timeout_s is not None:
        cfg["link_timeout_s"] = float(link_timeout_s)
    if adoptable:
        cfg["adoptable"] = [int(x) for x in sorted(adoptable)]
    return cfg


class RtMachine:
    has_firmware, link, adoptable = True, None, frozenset[int]()
    boot_ref: Callable[[Calib], tuple[float | None, ...] | None] | None = None
    enable_check: Callable[[], None] | None = None
    hold_enable: str | None = None
    zeros_unverified: str | None = None
    zeros_injected: str | None = None
    last_trip: str | None = None
    _motor_supply: str | None = None
    _t_off: float | None = None
    _proc: RtDaemonProcess | None = None
    _client: RtClient | None = None
    on_tape_cb: Callable[[list[TapeSample]], None] | None = None
    telemetry_cb: Callable[[Telemetry], None] | None = None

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
        self._rig_path, self.calib, self.clock = rig_path or (paths.ASSETS / "rig.json"), calib, clock or Clock()
        self.log, self._link_lost = log or EventLog(None, self.clock, raw=False), "not opened"
        self.lock_wait, self.silent_reboots, self.rx, self.jumps, self.driven_jumps = 0.0, 0, 0.0, 0, (0,) * 6
        self._aux_lock, self._aux = threading.Lock(), deque[tuple[float, int, str]](maxlen=256)

    def open(self) -> RtMachine:
        if self._client is not None:
            raise LinkError("RtMachine already open")
        ref = (self.boot_ref(self.calib) if self.boot_ref else None) or self.calib.home_crank()
        cfg = _calib_to_daemon_config(self.calib, self._link_timeout, ref, self.adoptable)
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
                    client.rpc(cmd, timeout_s=0.5) if client.connected else None
            client.close()
        proc.close() if proc is not None else None
        self._link_lost, self._motor_supply = "closed", None
        self.log.close()

    def _snap(self) -> Telemetry | None:
        c = self._client
        return None if (c is None or not c.connected or (self._proc is not None and self._proc.poll() is not None)) else c.latest_telemetry()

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
        if (s := self._snap()) is not None:
            return self.to_status(s)
        nans = np.full(6, np.nan)
        return Status(nans, nans.copy(), "fault", ("off",) * 6, self.lost or "no telemetry", False, float("nan"), float("nan"))

    def to_status(self, snap: Telemetry) -> Status:
        valid = np.array([(snap.qok >> i) & 1 for i in range(6)], dtype=bool)
        ts = snap.t_s + (0.0 if self._t_off is None else self._t_off)
        t_a, q_a = np.where(valid, ts, np.nan), np.where(valid, snap.q_read, np.nan)
        st = snap.board_state or ("fault" if not snap.link_up else "off")
        fault = self.last_trip if snap.tripped else (None if snap.link_up else (self._link_lost or "link down"))
        return Status(t_a, q_a, st, snap.drives, fault, snap.clearable and snap.link_up, ts, 0.0, snap.back)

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
            if why := (zeros_refusal(self.zeros_unverified, self.zeros_injected) or enable_refusal(self.qok, None)):
                raise ValueError(why)
        p = {"action": action} if leg is None else {"action": action, "leg": int(leg)}
        self._call_rpc("stop") if (action == "stop" and leg is None) else self._call_rpc("power", p)

    def origin(self, turns: dict[int, int], origin: dict[str, Any] | None = None) -> None:
        del origin
        if not turns or any(not 0 <= i < wire.N or type(k) is not int or abs(k) > 500 for i, k in turns.items()):
            raise ValueError(f"origin: invalid turns {turns!r}")
        self._call_rpc("origin", {"turns": [turns.get(i, wire.NO_TURN) for i in range(wire.N)]})
        self.calib = replace(self.calib, turns=tuple(turns.get(i, self.calib.turns[i]) for i in range(wire.N)))

    def set_calib(self, new: Calib) -> None:
        turns_changed = tuple(new.turns) != tuple(self.calib.turns)
        self.calib = new
        ref = (self.boot_ref(new) if self.boot_ref else None) or new.home_crank()
        if turns_changed and self.qok == 0x3F:
            with contextlib.suppress(ValueError, LinkError):
                self._call_rpc("origin", {"turns": [int(k) for k in new.turns]})
        with contextlib.suppress(ValueError, LinkError):
            self._call_rpc("config", {"cfg": _cfg_patch(new, ref)})

    def config_ref(self, q_ref: dict[int, float]) -> None:
        if not q_ref or any(not 0 <= i < wire.N for i in q_ref):
            raise ValueError(f"config q_ref: invalid {q_ref!r}")
        ref = tuple(q_ref.get(i) for i in range(wire.N))
        self._call_rpc("config", {"cfg": _cfg_patch(self.calib, ref)})

    def diag(self, wait: float = 1.0) -> dict[str, Any]:
        if not 0 < wait <= 5:
            raise ValueError(f"fw log: wait {wait!r} s: 0 < wait <= 5")
        try:
            text = self._require_client().rpc("diag", {"wait_s": float(wait)}, timeout_s=wait + 2.0)
        except RtRpcRefused as e:
            raise DiagRefused("streaming" if "streaming" in str(e) else "refused", str(e)) from e
        except RtError as e:
            raise DiagRefused("no_link", str(e)) from e
        return {"text": text, "complete": "LOG end\n" in text, "wait": wait}

    def esp(self, text: str, wait: float = 0.5) -> dict[str, Any]:
        t0 = self.clock.now()
        self._call_rpc("aux", {"text": text})
        end = time.monotonic() + max(0.0, min(5.0, float(wait)))
        last_n, quiet_at = 0, end
        while time.monotonic() < min(end, quiet_at):
            with self._aux_lock:
                got = [r for r in self._aux if r[0] >= t0]
            if len(got) > last_n:
                last_n, quiet_at = len(got), time.monotonic() + 0.05
            time.sleep(0.005)
        with self._aux_lock:
            rows = [{"t": round(t - t0, 4), "seq": sq, "text": tx} for t, sq, tx in self._aux if t >= t0]
        return {"sent": text, "lines": rows, "lost": 0}

    def esp_lines(self, n: int = 20) -> list[dict[str, Any]]:
        with self._aux_lock:
            return [{"t": round(t, 4), "seq": sq, "text": tx} for t, sq, tx in list(self._aux)[-n:]]

    def _kv(self, cmd: str, params: dict[str, Any]) -> dict[str, str]:
        return dict(tok.split("=", 1) for tok in self._call_rpc(cmd, params).split() if "=" in tok)

    def light(self, level: int) -> wire.LightState:
        return wire.LightState(level=int(self._kv("light", {"level": int(level)}).get("level", "0")), seq=0)

    def fan(self, level: int) -> wire.FanState:
        f = self._kv("fan", {"level": int(level)})
        return wire.FanState(int(f.get("level", "0")), int(f.get("pm", "0")), int(f.get("duty", "0")), f.get("kick") == "true", 0)

    def motor_power(self, level: int) -> MpwrState:
        f = self._kv("mpwr", {"level": int(level)})
        st = MpwrState(f.get("on") == "true", int(f.get("ms", "0")), int(f.get("dwell_ms", "0")), 0)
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
        now = self.clock.now()
        off = now - snap.t_s
        self._t_off = off if self._t_off is None else min(self._t_off, off)
        if snap.link_up:
            self._link_lost, self.rx = None, now
        self.telemetry_cb(snap) if self.telemetry_cb is not None else None

    def _handle_tape(self, samples: list[TapeSample]) -> None:
        self.on_tape_cb(samples) if self.on_tape_cb is not None else None

    def _handle_event(self, ev: dict[str, Any]) -> None:
        kind, reason = ev.get("event"), str(ev.get("reason", ""))
        if kind == "link_state":
            up = bool(ev.get("up", False))
            self._link_lost, self._motor_supply = (None, self._motor_supply) if up else (reason or "link down", None)
            self.log.add("rt_link_state", up=up, reason=reason)
        elif kind == "motor_supply":
            self._motor_supply = "on" if ev.get("on") else "off"
        elif kind == "aux_line":
            with self._aux_lock:
                self._aux.append((self.clock.now(), int(ev.get("seq", 0)), str(ev.get("text", ""))))
        elif kind in ("trip", "fatal"):
            msg = reason or ("guard trip" if kind == "trip" else "fatal")
            setattr(self, "last_trip" if kind == "trip" else "_link_lost", msg)
            self.log.add(f"rt_{kind}", reason=msg)
