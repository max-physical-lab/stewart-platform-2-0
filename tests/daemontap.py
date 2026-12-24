"""A stand-in for sp2-daemon that runs the real one behind it and relays its IPC socket: the dispatch counter of the move-job acceptance
tests (tests/test_move_job_emu.py), kept outside the host, so a host that loses or skips its own bookkeeping cannot hide a dispatch.

Launched in the daemon's place (SP2_DAEMON_BIN names a launcher that runs this file, tests/jobhub.py) with the daemon's own arguments, it
runs SP2_ACC_DAEMON with `--sock <the host's socket>.inner`, listens on the host's socket once the daemon's is up, and relays bytes both ways.
The host's frames are read whole (u32 length, kind, body: host/rtclient/protocol.py read_frame); after a JSON command whose `cmd` is in
TRACKED has gone on to the daemon, one JSON line is appended to SP2_ACC_TAP: {cmd, traj_id, wall, tap (this process's pid)} and, for a load,
the trajectory's sample count and its first and last pose. The daemon's frames go back unread. The daemon's exit is this process's, with
its code; TERM, INT and HUP are passed on to it. Standard library only: it runs under `python -I`."""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

TRACKED = ("load_trajectory", "start_trajectory", "start_recovery")
KIND_JSON_CMD = 0x01  # host/rtclient/protocol.py KIND_JSON_CMD
CHUNK = 1 << 16


def recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            return None
        buf += part
    return bytes(buf)


def record(fd: int, cmd: dict) -> None:
    """One line for a tracked command, appended whole (O_APPEND): a killed tap leaves every line it finished."""
    row = {"cmd": cmd["cmd"], "traj_id": cmd.get("traj_id"), "wall": time.time(), "tap": os.getpid()}
    if cmd["cmd"] == "load_trajectory":
        poses = cmd.get("poses") or []
        row.update(n=len(poses), first=poses[0] if poses else None, last=poses[-1] if poses else None)
        row["recovery"] = bool(cmd.get("recovery"))
    os.write(fd, (json.dumps(row) + "\n").encode())


def host_to_daemon(down: socket.socket, up: socket.socket, fd: int) -> None:
    try:
        while (head := recv_exact(down, 4)) is not None:
            body = recv_exact(down, struct.unpack("<I", head)[0])
            if body is None:
                return
            up.sendall(head + body)
            if body[0] == KIND_JSON_CMD:
                cmd = json.loads(body[1:])
                if cmd.get("cmd") in TRACKED:
                    record(fd, cmd)
    except OSError:
        return
    finally:
        for s in (down, up):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def daemon_to_host(up: socket.socket, down: socket.socket) -> None:
    try:
        while data := up.recv(CHUNK):
            down.sendall(data)
    except OSError:
        return


def connect(path: str) -> socket.socket:
    """The daemon's socket, which may be bound a moment before it listens (a refusal then is asked again, for at most 3 s)."""
    deadline = time.monotonic() + 3.0
    while True:
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            up.connect(path)
            return up
        except OSError:
            up.close()
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def serve(listener: socket.socket, inner: str, fd: int) -> None:
    while True:
        try:
            down, _ = listener.accept()
            up = connect(inner)
        except OSError:
            return
        threading.Thread(target=host_to_daemon, args=(down, up, fd), daemon=True).start()
        threading.Thread(target=daemon_to_host, args=(up, down), daemon=True).start()


def main(argv: list[str]) -> int:
    args = list(argv)
    at = args.index("--sock") + 1
    outer = args[at]
    inner = args[at] = f"{outer}.inner"
    fd = os.open(os.environ["SP2_ACC_TAP"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    child = subprocess.Popen([os.environ["SP2_ACC_DAEMON"], *args], stdin=subprocess.DEVNULL)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda s, _f: child.poll() is None and child.send_signal(s))
    while not os.path.exists(inner):
        if (rc := child.poll()) is not None:
            return rc
        time.sleep(0.005)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(outer)
    listener.listen(4)
    threading.Thread(target=serve, args=(listener, inner, fd), daemon=True).start()
    rc = child.wait()
    listener.close()
    try:
        os.unlink(inner)
    except OSError:
        pass
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
