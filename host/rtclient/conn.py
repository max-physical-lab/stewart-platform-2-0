"""Process supervisor and Unix-socket IPC client for `sp2-daemon`."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import protocol as proto
from .protocol import TapeSample, Telemetry

_LOG = logging.getLogger(__name__)


class RtError(RuntimeError):
    """Raised when `sp2-daemon` cannot be launched, contacted, or rejects an RPC."""


class RtDaemonProcess:
    """Manages one `sp2-daemon` child process and its temporary socket/config files."""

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
        self.sock_path = sock_path or (self._tmpdir / "sp2.sock")
        self._cfg_path: Path | None = None
        cmd = [str(binary), "--sock", str(self.sock_path), "--serial", serial_device, "--rig", str(rig_path), "--rate", f"{rate_hz:.6g}"]
        if link_timeout_s is not None:
            cmd.extend(["--link-timeout", f"{link_timeout_s:.6g}"])
        if config is not None:
            self._cfg_path = self._tmpdir / "config.json"
            self._cfg_path.write_text(json.dumps(config), encoding="utf-8")
            cmd.extend(["--config", str(self._cfg_path)])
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
    __slots__ = ("event", "ok", "text")

    def __init__(self) -> None:
        self.event, self.ok, self.text = threading.Event(), False, ""


class RtClient:
    """Thread-safe client for `sp2-daemon`'s `sp2.rt/1` Unix domain socket."""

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
        self._tx_lock, self._state_lock = threading.Lock(), threading.Lock()
        self._next_id = 1
        self._pending: dict[int, _PendingRpc] = {}
        self._latest: Telemetry | None = None
        self._closed = threading.Event()
        self._rx_error: str | None = None
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(connect_timeout_s)
        try:
            sock.connect(str(sock_path))
        except OSError as e:
            sock.close()
            raise RtError(f"connect {sock_path}: {e}") from e
        sock.settimeout(None)
        self._sock = sock
        self._rx_thread = threading.Thread(target=self._rx_loop, name="rt-ipc-rx", daemon=True)
        self._rx_thread.start()

    @property
    def connected(self) -> bool:
        return not self._closed.is_set()

    @property
    def rx_error(self) -> str | None:
        return self._rx_error

    def latest_telemetry(self) -> Telemetry | None:
        with self._state_lock:
            return self._latest

    def _send_raw(self, data: bytes) -> None:
        if self._closed.is_set():
            raise RtError("IPC client is closed")
        with self._tx_lock:
            try:
                self._sock.sendall(data)
            except OSError as e:
                raise RtError(f"IPC send failed: {e}") from e

    def send_pose_target(self, pose: Sequence[float], ttl_s: float) -> None:
        self._send_raw(proto.pack_fast_target(proto.KIND_BIN_POSE, tuple(float(x) for x in pose), ttl_s))

    def send_crank_target(self, q: Sequence[float], ttl_s: float) -> None:
        self._send_raw(proto.pack_fast_target(proto.KIND_BIN_CRANK, tuple(float(x) for x in q), ttl_s))

    def rpc(self, cmd: str, params: dict[str, Any] | None = None, timeout_s: float = 2.0) -> str:
        waiter = _PendingRpc()
        with self._state_lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = waiter
        body: dict[str, Any] = {"cmd": cmd, "id": req_id, **(params or {})}
        try:
            self._send_raw(proto.pack_json_cmd(body))
            if not waiter.event.wait(timeout_s):
                raise RtError(f"IPC RPC {cmd!r} (id={req_id}) timed out after {timeout_s:.2f} s")
        finally:
            with self._state_lock:
                self._pending.pop(req_id, None)
        if not waiter.ok:
            raise RtError(f"IPC RPC {cmd!r} refused: {waiter.text}")
        return waiter.text

    def load_trajectory(self, traj_id: int, dt: float, poses: Sequence[Sequence[float]], timeout_s: float = 5.0) -> str:
        return self.rpc("load_trajectory", {"traj_id": int(traj_id), "dt": float(dt), "poses": [[float(v) for v in r] for r in poses]}, timeout_s=timeout_s)

    def _rx_loop(self) -> None:
        try:
            while not self._closed.is_set():
                frame = proto.read_frame(self._sock)
                if frame is None:
                    self._rx_error = "sp2-daemon closed IPC socket"
                    break
                self._dispatch(frame[0], frame[1])
        except (OSError, EOFError, ValueError) as e:
            if not self._closed.is_set():
                self._rx_error = str(e)
        finally:
            self._closed.set()
            self._fail_pending(self._rx_error or "IPC closed")

    def _dispatch(self, kind: int, payload: bytes) -> None:
        if kind == proto.KIND_BIN_TELEMETRY:
            snap = proto.decode_telemetry(payload)
            with self._state_lock:
                self._latest = snap
            if self._on_telemetry is not None:
                self._on_telemetry(snap)
        elif kind == proto.KIND_BIN_TAPE:
            samples = proto.decode_tape_batch(payload)
            if samples and self._on_tape is not None:
                self._on_tape(samples)
        elif kind == proto.KIND_JSON_EVENT:
            ev = json.loads(payload.decode("utf-8"))
            if isinstance(ev, dict) and ev.get("event") == "reply":
                with self._state_lock:
                    waiter = self._pending.get(int(ev.get("id", 0)))
                if waiter is not None:
                    waiter.ok, waiter.text = bool(ev.get("ok", False)), str(ev.get("text", ""))
                    waiter.event.set()
            elif isinstance(ev, dict) and self._on_event is not None:
                self._on_event(ev)
        else:
            _LOG.debug("rtclient: ignoring unknown IPC frame kind 0x%02x", kind)

    def _fail_pending(self, why: str) -> None:
        with self._state_lock:
            waiters = list(self._pending.values())
        for w in waiters:
            w.ok, w.text = False, why
            w.event.set()

    def close(self) -> None:
        self._closed.set()
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            self._sock.close()
        if self._rx_thread.is_alive() and threading.current_thread() is not self._rx_thread:
            self._rx_thread.join(timeout=1.0)
        self._fail_pending("IPC client closed")
