"""A camd's ball head for the tests of a camera's life (test_camera_life.py, test_camera_life_emu.py): a socket that answers every subscriber and
sends it what `lines` yields, and can be told to break, to fall silent and to answer late. No camera."""

from __future__ import annotations

import json
import os
import random
import socket
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

from vision.detect import DetectorSpec
from vision.remote import RemoteSensor


def frames(every: float = 0.01) -> Iterator[tuple[float, str]]:
    """(s to wait first, what to send): a frame each `every` s."""
    while True:
        yield every, "frame"


def slow(seed: int = 0) -> Iterator[tuple[float, str]]:
    """The REAL camera of 12-25: 45 frames/s in the mean, a gap of 50 to 210 ms about four times a second (110 of them in 26 s)."""
    r = random.Random(seed)
    while True:
        gap = r.uniform(0.05, 0.21) if r.random() < 0.095 else 1 / 90
        while gap > 0.2:  # (camd sends a heartbeat when no frame came for 0.2 s)
            yield 0.2, "hb"
            gap -= 0.2
        yield gap, "frame"


def silent_after(s: float) -> Callable[[], Iterator[tuple[float, str]]]:
    """Frames for `s` seconds, then heartbeats only: camd is up and its camera gives nothing."""

    def lines():
        end = time.monotonic() + s
        while time.monotonic() < end:
            yield 0.01, "frame"
        while True:
            yield 0.2, "hb"

    return lines


class Camd:
    def __init__(self, lines: Callable[[], Iterator[tuple[float, str]]] = frames, delay: float = 0.0, px: Any = None):
        self.lines, self.delay, self.px = lines, delay, px
        self.path = os.path.join(tempfile.mkdtemp(), "camd.sock")
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(64)
        self.lock = threading.Lock()
        self.opened = self.left = self.most = self.drops = 0
        self.conns: list[socket.socket] = []
        threading.Thread(target=self._accept, name="fake-camd", daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), name="fake-camd", daemon=True).start()

    def _client(self, conn: socket.socket) -> None:
        with conn:
            with conn.makefile("rb") as rd:
                rd.readline()
            time.sleep(self.delay)
            try:
                conn.sendall(json.dumps({"op": "ok", "info": {"size": [1280, 960]}, "clock": "monotonic"}).encode() + b"\n")
            except OSError:
                return
            with self.lock:
                self.opened += 1
                self.conns.append(conn)
                self.most = max(self.most, len(self.conns))
            try:
                for k, (wait, what) in enumerate(self.lines()):
                    time.sleep(wait)
                    now = time.monotonic()
                    line = (
                        {"op": "hb", "mono": now}
                        if what == "hb"
                        else {"k": k, "t": now, "ready": now, "px": self.px, "d_px": 20.0, "conf": 0.9, "mode": "track", "lum": 100.0}
                    )
                    conn.sendall((json.dumps(line) + "\n").encode())
            except OSError:
                pass
            with self.lock:
                self.left += 1
                if conn in self.conns:
                    self.conns.remove(conn)

    @property
    def subscribers(self) -> int:
        with self.lock:
            return len(self.conns)

    def drop(self) -> int:
        """Every subscriber's socket closed (a camd that exits and is started again); the next subscriber is answered. -> how many were."""
        with self.lock:
            conns, self.conns = self.conns, []
            self.drops += 1
        for conn in conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # (it left already)
        return len(conns)

    def close(self) -> None:
        self.srv.close()
        self.drop()


def lazy(camd: Camd, clock: Callable[[], float] | None = None) -> RemoteSensor:
    return RemoteSensor(camd.path, DetectorSpec(), 650.0, 1280, 960, clock=clock, lazy=True, queue_max=64)


def until(pred: Callable[[], Any], timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.002)
    return bool(pred())
