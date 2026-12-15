"""Process supervisor and Unix-socket IPC client for `sp2-daemon`."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import protocol as proto
from .protocol import TapeSample, Telemetry


class RtError(RuntimeError):
    """Transport, startup, or timeout failure talking to `sp2-daemon`."""


class RtRpcRefused(RtError):
    """The daemon or G474 explicitly answered an RPC with `ok=false`."""


class RtDaemonProcess:
    def __init__(
        self,
        binary: Path,
        serial_device: str,
        rig_path: Path,
        config: dict[str, Any] | None = None,
        rate_hz: float = 800.0,
        link_timeout_s: float | None = None,
        sock_path: Path | None = None,
        startup_timeout_s: float = 5.0,
    ) -> None:
        if not binary.is_file():
            raise RtError(f"sp2-daemon binary not found at {binary}; build with `cargo build --release` in rtcore/")
        self._tmpdir = Path(tempfile.mkdtemp(prefix="sp2-rt-"))
        self.sock_path, self._cfg_path = sock_path or (self._tmpdir / "sp2.sock"), None
        cmd = [str(binary), "--sock", str(self.sock_path), "--serial", serial_device, "--rig", str(rig_path), "--rate", f"{rate_hz:.6g}"]
        if link_timeout_s is not None:
            cmd += ["--link-timeout", f"{link_timeout_s:.6g}"]
        if config is not None:
            self._cfg_path = self._tmpdir / "config.json"
            self._cfg_path.write_text(json.dumps(config), encoding="utf-8")
            cmd += ["--config", str(self._cfg_path)]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + startup_timeout_s
            while time.monotonic() < deadline:
                if (rc := self.proc.poll()) is not None:
                    raise RtError(f"sp2-daemon exited prematurely with code {rc}")
                if self.sock_path.exists():
                    return
                time.sleep(0.01)
            raise RtError(f"sp2-daemon did not create socket {self.sock_path} within {startup_timeout_s:.1f} s")
        except BaseException:
            self.close()
            raise

    def poll(self) -> int | None:
        return self.proc.poll()

    def close(self, timeout_s: float = 2.0) -> None:
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                self.proc.terminate()
            try:
                self.proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    self.proc.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(timeout=1.0)
        for p in (self.sock_path, self._cfg_path):
            if p is not None:
                with contextlib.suppress(OSError):
                    p.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            os.rmdir(self._tmpdir)


class _PendingRpc:
    __slots__ = ("event", "ok", "text", "transport_err")

    def __init__(self) -> None:
        self.event, self.ok, self.text, self.transport_err = threading.Event(), False, "", False


class RtClient:
    def __init__(
        self,
        sock_path: Path,
        on_telemetry: Callable[[Telemetry], None] | None = None,
        on_tape: Callable[[list[TapeSample]], None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        connect_timeout_s: float = 3.0,
    ) -> None:
        self.sock_path = sock_path
        self._on_telemetry, self._on_tape, self._on_event = on_telemetry, on_tape, on_event
        self._tx_lock, self._state_lock, self._next_id = threading.Lock(), threading.Lock(), 1
        self._pending: dict[int, _PendingRpc] = {}
        self._latest: Telemetry | None = None
        self._closed, self._rx_error = threading.Event(), None
        self._sock = self._connect_with_retry(sock_path, connect_timeout_s)
        self._rx_thread = threading.Thread(target=self._rx_loop, name="rt-ipc-rx", daemon=True)
        self._rx_thread.start()

    @staticmethod
    def _connect_with_retry(sock_path: Path, timeout_s: float) -> socket.socket:
        deadline = time.monotonic() + timeout_s
        while True:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(max(0.1, deadline - time.monotonic()))
            try:
                sock.connect(str(sock_path))
                sock.settimeout(None)
                with contextlib.suppress(OSError):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", 2, 0))
                return sock
            except (FileNotFoundError, ConnectionRefusedError) as e:
                sock.close()
                if time.monotonic() >= deadline:
                    raise RtError(f"connect {sock_path}: {e}") from e
                time.sleep(0.01)
            except OSError as e:
                sock.close()
                raise RtError(f"connect {sock_path}: {e}") from e

    @property
    def connected(self) -> bool:
        return not self._closed.is_set()

    @property
    def rx_error(self) -> str | None:
        return self._rx_error

    def latest_telemetry(self) -> Telemetry | None:
        with self._state_lock:
            return None if self._closed.is_set() else self._latest

    def _send_raw(self, data: bytes) -> None:
        if self._closed.is_set():
            raise RtError("IPC client is closed")
        with self._tx_lock:
            try:
                self._sock.sendall(data)
            except OSError as e:
                raise RtError(f"IPC send failed: {e}") from e

    def send_pose_target(self, pose: Sequence[float], ttl_s: float) -> None:
        self._send_raw(proto.pack_fast_target(proto.KIND_BIN_POSE, tuple(map(float, pose)), ttl_s))

    def send_crank_target(self, q: Sequence[float], ttl_s: float) -> None:
        self._send_raw(proto.pack_fast_target(proto.KIND_BIN_CRANK, tuple(map(float, q)), ttl_s))

    def rpc(self, cmd: str, params: dict[str, Any] | None = None, timeout_s: float = 2.0) -> str:
        waiter = _PendingRpc()
        with self._state_lock:
            req_id, self._next_id = self._next_id, self._next_id + 1
            self._pending[req_id] = waiter
        try:
            self._send_raw(proto.pack_json_cmd({"cmd": cmd, "id": req_id, **(params or {})}))
            if not waiter.event.wait(timeout_s):
                raise RtError(f"IPC RPC {cmd!r} (id={req_id}) timed out after {timeout_s:.2f} s")
        finally:
            with self._state_lock:
                self._pending.pop(req_id, None)
        if not waiter.ok:
            raise (RtError if waiter.transport_err else RtRpcRefused)(waiter.text)
        return waiter.text

    def load_trajectory(self, traj_id: int, dt: float, poses: Sequence[Sequence[float]], timeout_s: float = 5.0) -> str:
        return self.rpc("load_trajectory", {"traj_id": int(traj_id), "dt": float(dt), "poses": [list(map(float, r)) for r in poses]}, timeout_s=timeout_s)

    def _drop_sock(self) -> None:
        for fn in (lambda: self._sock.shutdown(socket.SHUT_RDWR), self._sock.close):
            with contextlib.suppress(OSError):
                fn()

    def _rx_loop(self) -> None:
        try:
            while not self._closed.is_set():
                if (frame := proto.read_frame(self._sock)) is None:
                    self._rx_error = "sp2-daemon closed IPC socket"
                    break
                self._dispatch(frame[0], frame[1])
        except Exception as e:  # noqa: BLE001 — thread boundary: any error closes socket to trigger daemon estop
            if not self._closed.is_set():
                self._rx_error = f"{type(e).__name__}: {e}"
        finally:
            self._closed.set()
            with self._state_lock:
                self._latest = None
            self._drop_sock()
            self._fail_pending(self._rx_error or "IPC closed")

    def _dispatch(self, kind: int, payload: bytes) -> None:
        if kind == proto.KIND_BIN_TELEMETRY:
            snap = proto.decode_telemetry(payload)
            with self._state_lock:
                self._latest = snap
            if self._on_telemetry is not None:
                self._on_telemetry(snap)
        elif kind == proto.KIND_BIN_TAPE:
            if (samples := proto.decode_tape_batch(payload)) and self._on_tape is not None:
                self._on_tape(samples)
        elif kind == proto.KIND_JSON_EVENT:
            ev = json.loads(payload.decode("utf-8"))
            if isinstance(ev, dict) and ev.get("event") == "reply":
                with self._state_lock:
                    waiter = self._pending.pop(int(ev.get("id", 0)), None)
                if waiter is not None:
                    waiter.ok, waiter.text = bool(ev.get("ok", False)), str(ev.get("text", ""))
                    waiter.event.set()
            elif isinstance(ev, dict) and self._on_event is not None:
                self._on_event(ev)

    def _fail_pending(self, why: str) -> None:
        with self._state_lock:
            waiters = list(self._pending.values())
            self._pending.clear()
        for w in waiters:
            w.ok, w.text, w.transport_err = False, why, True
            w.event.set()

    def close(self) -> None:
        self._closed.set()
        with self._state_lock:
            self._latest = None
        self._drop_sock()
        if self._rx_thread.is_alive() and threading.current_thread() is not self._rx_thread:
            self._rx_thread.join(timeout=1.0)
        self._fail_pending("IPC client closed")
