"""Process supervisor and Unix-socket IPC client for `sp2-daemon`."""

from __future__ import annotations

import contextlib
import json
import os
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from host.base.fwcfg import STEWART
from hwc.ops import durable

from . import protocol as proto
from .protocol import TapeSample, Telemetry


class RtError(RuntimeError):
    pass


class RtRpcRefused(RtError):
    pass


PIECE = 256  # poses of a path in one message: about 1 ms to pack, in which no other thread of the hub runs
# bytes the daemon may leave unread before the host takes it for dead. Two starts may be under way at once, a page's and the idle park's
# (host/served/realstart.py), so a piece of each one's path (up to 38 kB) may be unread together, beside 2 s of a stream's targets (13 kB/s)
SEND_BUFFER = 128 * 1024
STDERR_TAIL = 20  # lines of the daemon's stderr an early-exit error carries (#1470)


class RtDaemonProcess:
    """The daemon's process. Its stderr is passed through to the hub's line by line, and the last STDERR_TAIL lines are kept,
    so a daemon that exits at start names its own reason in the error (#1470: a land gate saw only `code 1`)."""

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
        clock_path: Path | None = None,
        raw_base: str | Path | None = None,
        raised: bool = False,  # the caller's thread runs in a raised class, which the daemon is started to go with
    ) -> None:
        if not binary.is_file():
            raise RtError(f"sp2-daemon binary not found at {binary}; build with `cargo build --release` in rtcore/")
        self._tmpdir = Path(tempfile.mkdtemp(prefix="sp2-rt-"))
        self.sock_path, self._cfg_path = sock_path or (self._tmpdir / "sp2.sock"), None
        cmd = [
            str(binary),
            "--sock",
            str(self.sock_path),
            "--serial",
            serial_device,
            "--rig",
            str(rig_path),
            "--rate",
            f"{rate_hz:.6g}",
        ]
        if link_timeout_s is not None:
            cmd += ["--link-timeout", f"{link_timeout_s:.6g}"]
        # The host's link clock: the daemon judges status freshness on it (rtcore link_clock.rs).
        if clock_path is not None:
            cmd += ["--clock", str(clock_path)]
        # The raw link log (`<log>.raw`): the daemon records every byte of the link there, from its first byte (#1319).
        if raw_base is not None:
            cmd += ["--raw-base", str(raw_base)]
        # the daemon's threads that carry this hub's targets and Stops run at this hub's class (rtcore os_rt.rs `HubClass`, #1990)
        if raised:
            cmd.append("--raised")
        if config is not None:
            self._cfg_path = self._tmpdir / "config.json"
            durable.replace_file(self._cfg_path, json.dumps(config).encode(), fullsync=False)
            cmd += ["--config", str(self._cfg_path)]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self._stderr_tail: deque[str] = deque(maxlen=STDERR_TAIL)
        self._stderr_pump = threading.Thread(target=self._pump_stderr, name="sp2-daemon-stderr", daemon=True)
        self._stderr_pump.start()
        try:
            deadline = time.monotonic() + startup_timeout_s
            while time.monotonic() < deadline:
                if (rc := self.proc.poll()) is not None:
                    self._stderr_pump.join(timeout=1.0)  # the pipe closes with the process: the tail is complete
                    tail = "\n".join(self._stderr_tail) or "(nothing on stderr)"
                    raise RtError(f"sp2-daemon exited prematurely with code {rc}; its stderr ends:\n{tail}")
                if self.sock_path.exists():
                    return
                time.sleep(0.01)
            raise RtError(f"sp2-daemon did not create socket {self.sock_path} within {startup_timeout_s:.1f} s")
        except BaseException:
            self.close()
            raise

    def _pump_stderr(self) -> None:
        """The daemon's stderr, passed to the hub's as it comes; the last lines kept for an early-exit error."""
        pipe = self.proc.stderr
        if pipe is None:
            return
        with pipe:
            for raw in pipe:
                line = raw.decode("utf-8", "replace")
                self._stderr_tail.append(line.rstrip("\n"))
                # The pump never stops reading: a pipe left full would block the daemon's next write to stderr.
                with contextlib.suppress(OSError, ValueError, AttributeError):
                    sys.stderr.write(line)
                    sys.stderr.flush()

    def poll(self) -> int | None:
        return self.proc.poll()

    def close(self, timeout_s: float = 2.0) -> None:
        for fn, wait in ((self.proc.terminate, timeout_s), (self.proc.kill, 1.0)):
            if self.proc.poll() is None:
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    fn()
                    self.proc.wait(timeout=wait)
        for p in (self.sock_path, self._cfg_path):
            if p is not None:
                with contextlib.suppress(OSError):
                    p.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            os.rmdir(self._tmpdir)


class _PendingRpc:
    __slots__ = ("event", "ok", "text", "transport_err")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.ok = False
        self.text = ""
        self.transport_err = False


class RpcTicket:
    """A sent RPC whose reply can be awaited after the caller has installed its immediate safety state."""

    def __init__(self, client: RtClient, req_id: int, cmd: str, pending: _PendingRpc, deadline: float) -> None:
        self.client, self.req_id, self.cmd, self.pending, self.deadline = client, req_id, cmd, pending, deadline

    def cancel(self) -> None:
        with self.client._state_lock:
            self.client._pending.pop(self.req_id, None)

    def answered(self) -> bool:
        """Whether the daemon took it, without waiting: False while its answer may still come; what `wait` raises once it was refused or its time is up."""
        if not self.pending.event.is_set() and time.monotonic() < self.deadline:
            return False
        self.wait()
        return True

    def wait(self) -> str:
        try:
            if not self.pending.event.wait(max(0.0, self.deadline - time.monotonic())):
                raise RtError(f"IPC RPC {self.cmd!r} (id={self.req_id}) timed out before its reply")
        finally:
            self.cancel()
        if not self.pending.ok:
            raise (RtError if self.pending.transport_err else RtRpcRefused)(self.pending.text)
        return self.pending.text


class RtClient:
    def __init__(
        self,
        sock_path: Path,
        on_telemetry: Callable[[Telemetry], None] | None = None,
        on_tape: Callable[[list[TapeSample]], None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        connect_timeout_s: float = 3.0,
        axes: int = STEWART.n,  # what the daemon is built for: the binary layouts are that long
    ) -> None:
        self.sock_path, self._axes = sock_path, axes
        self._on_telemetry = on_telemetry
        self._on_tape = on_tape
        self._on_event = on_event
        self._tx_lock, self._state_lock, self._next_id = threading.Lock(), threading.Lock(), 1
        self._pending: dict[int, _PendingRpc] = {}
        self._latest: Telemetry | None = None
        self.rx_error: str | None = None
        self._closed, self._sock = threading.Event(), self._connect_with_retry(sock_path, connect_timeout_s)
        self._rx_thread = threading.Thread(target=self._rx_loop, name="rt-ipc-rx", daemon=True)
        self._rx_thread.start()

    @staticmethod
    def _connect_with_retry(sock_path: Path, timeout_s: float) -> socket.socket:
        deadline = time.monotonic() + timeout_s
        while True:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.settimeout(max(0.1, deadline - time.monotonic()))
                sock.connect(str(sock_path))
                sock.settimeout(None)
                if sock.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF) < SEND_BUFFER:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER)
                # (a send that does not wait, with reads that do: macOS ignores MSG_DONTWAIT on a send; a full buffer answered after 0.3 ms)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", 0, 1))
                return sock
            except OSError as e:
                sock.close()
                if not isinstance(e, (FileNotFoundError, ConnectionRefusedError)) or time.monotonic() >= deadline:
                    raise RtError(f"connect {sock_path}: {e}") from e
                time.sleep(0.01)

    @property
    def connected(self) -> bool:
        return not self._closed.is_set()

    def latest_telemetry(self) -> Telemetry | None:
        with self._state_lock:
            return None if self._closed.is_set() else self._latest

    def unread(self) -> bool:
        """Whether the daemon has sent something that is not read yet."""
        try:
            (looked := select.poll()).register(self._sock, select.POLLIN)
        except ValueError:  # (closed)
            return False
        return bool(looked.poll(0))

    def _send_raw(self, data: bytes | Callable[[], bytes | None]) -> bool:
        """Never waits, so a caller may hold a lock a Stop needs. A full buffer means one thing, that the daemon does not read: the connection ends
        with it (part of a message may be in), at which a daemon that comes back stops the drives, and the host's loop reads `rx_error`."""
        if self._closed.is_set():
            raise RtError("IPC client is closed")
        try:
            with self._tx_lock:
                frame = data() if callable(data) else data
                if frame is None:
                    return False
                self._sock.sendall(frame)
                return True
        except OSError as e:
            full = isinstance(e, BlockingIOError)
            why = "sp2-daemon does not read what the host sends it" if full else f"IPC send failed: {e}"
            self.rx_error = self.rx_error or why
            self._teardown(why)
            raise RtError(why) from e

    def send_pose_target(self, pose: Sequence[float], ttl_s: float | Callable[[], float | None]) -> bool:
        """A computed lifetime is read under the send lock. None withdraws the target."""
        values = tuple(map(float, pose))

        def packet() -> bytes | None:
            ttl = ttl_s() if callable(ttl_s) else ttl_s
            return None if ttl is None else proto.pack_fast_target(proto.KIND_BIN_POSE, values, ttl, self._axes)

        return self._send_raw(packet)

    def begin_rpc(self, cmd: str, params: dict[str, Any] | None = None, timeout_s: float = 2.0) -> RpcTicket:
        """Send now; let the caller wait after its safety handover, without delaying the request."""
        pending = _PendingRpc()
        with self._state_lock:
            req_id, self._next_id = self._next_id, self._next_id + 1
            self._pending[req_id] = pending
        ticket = RpcTicket(self, req_id, cmd, pending, time.monotonic() + timeout_s)
        try:
            self._send_raw(proto.pack_json_cmd({**(params or {}), "cmd": cmd, "id": req_id}))
        except BaseException:
            ticket.cancel()
            raise
        return ticket

    def rpc(self, cmd: str, params: dict[str, Any] | None = None, timeout_s: float = 2.0) -> str:
        return self.begin_rpc(cmd, params, timeout_s).wait()

    def load_trajectory(
        self,
        traj_id: int,
        dt: float,
        poses: Sequence[Sequence[float]],
        timeout_s: float = 5.0,
        *,
        recovery: bool = False,
    ) -> None:
        """The path `traj_id` to the daemon, staged when this returns. It goes in pieces, each answered before the next is packed, so what another
        thread sends meanwhile (a Stop) waits for one piece at most, here and in the daemon. `timeout_s` is for the whole path."""
        end, of = time.monotonic() + timeout_s, len(poses)
        for first in range(0, max(1, of), PIECE):
            self.rpc(
                "load_trajectory",
                {
                    "traj_id": int(traj_id),
                    "dt": float(dt),
                    "first": first,
                    "of": of,
                    "poses": [list(map(float, r)) for r in poses[first : first + PIECE]],
                    "recovery": recovery,
                },
                timeout_s=max(0.0, end - time.monotonic()),
            )

    def _rx_loop(self) -> None:
        try:
            while not self._closed.is_set():
                if (frame := proto.read_frame(self._sock)) is None:
                    self.rx_error = self.rx_error or "sp2-daemon closed IPC socket"
                    break
                self._dispatch(*frame)
        except Exception as e:  # noqa: BLE001 — thread boundary: any error closes socket to trigger daemon estop
            if not self._closed.is_set():
                self.rx_error = f"{type(e).__name__}: {e}"
        finally:
            self._teardown(self.rx_error or "IPC closed")

    def _teardown(self, why: str) -> None:
        self._closed.set()
        with self._state_lock:
            self._latest, waiters = None, list(self._pending.values())
            self._pending.clear()
        for fn in (lambda: self._sock.shutdown(socket.SHUT_RDWR), self._sock.close):
            with contextlib.suppress(OSError):
                fn()
        for w in waiters:
            w.ok, w.text, w.transport_err = False, why, True
            w.event.set()

    def _dispatch(self, kind: int, payload: bytes) -> None:
        if kind == proto.KIND_BIN_TELEMETRY:
            snap = proto.decode_telemetry(payload, self._axes)
            with self._state_lock:
                self._latest = snap
            if self._on_telemetry is not None:
                self._on_telemetry(snap)
        elif kind == proto.KIND_BIN_TAPE:
            if (samples := proto.decode_tape_batch(payload, self._axes)) and self._on_tape is not None:
                self._on_tape(samples)
        elif kind == proto.KIND_JSON_EVENT and isinstance(ev := json.loads(payload.decode("utf-8")), dict):
            if ev.get("event") == "reply":
                with self._state_lock:
                    w = self._pending.pop(int(ev.get("id", 0)), None)
                if w is not None:
                    w.ok, w.text = bool(ev.get("ok", False)), str(ev.get("text", ""))
                    w.event.set()
                elif self._on_event is not None:
                    # no waiter (it timed out): handed to the owner, which logs it
                    self._on_event(
                        {"event": "reply_unmatched", "id": ev.get("id"), "ok": ev.get("ok"), "text": ev.get("text")}
                    )
            elif self._on_event is not None:
                self._on_event(ev)

    def close(self) -> None:
        self._teardown("IPC client closed")
        if self._rx_thread.is_alive() and threading.current_thread() is not self._rx_thread:
            self._rx_thread.join(timeout=1.0)
