"""RemoteSensor: the host's view of camd's ball head (vision/camd_uds.py). The same interface as VisionSensor (update, idle_until,
stop, wait, report, stamp), with the detection done in camd: the host receives one line per frame, not the pixels.

Why detections and not frames: 147 MB/s of gray frames at 120 fps would cost the host more to copy than to detect, and
the detector on the host would take the GIL from the 800 Hz tick (host/served/realrun.py). The prior stays with the detector (it is
VisionSensor's, inside camd). Decoys need the host's pose, so this sensor has none: a dark ball is told from the room by its size
(vision/cli.py ball_gate).

`python -m vision.remote --probe SECONDS` prints this sensor's report for SECONDS (the bring-up's latency measurement).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import socket
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

from hw.camera import Frame

from .clockmap import Anchor
from .detect import DetectorSpec
from .sensor import NO_TRUTH
from core import paths


class RemoteSensor:
    virtual = False
    stamp = "camd"  # the stamp is camd's monotonic grab time (one clock with the host on this machine)

    def __init__(
        self,
        sock: str,
        spec: DetectorSpec,
        f: float,
        w: int,
        h: int,
        *,
        stamp_lag: float = 0.0,
        clock: Callable[[], float] | None = None,
        px_map: Callable[[np.ndarray], np.ndarray] | None = None,
        queue_max: int = 16,
        dead_after: float = 0.5,
    ):
        self.clock, self.px_map, self.stamp_lag = clock or time.monotonic, px_map, stamp_lag
        self.anchor, self.last_t = Anchor(), -np.inf
        self.queue: deque[Frame] = deque(maxlen=queue_max)
        self.lock = threading.Lock()
        self.error: str | None = None
        self.stopped = False
        self.n = dict(frames=0, found=0, reanchored=0, heartbeats=0, dropped_queue=0)
        self.lat: deque[float] = deque(maxlen=1000)  # ready − t, s
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5.0)
        self.sock.connect(sock)
        self.sock.sendall(
            (
                json.dumps(
                    {
                        "op": "subscribe",
                        "head": "ball",
                        "spec": dataclasses.asdict(spec),
                        "f": f,
                        "center": [w / 2, h / 2],
                        "stamp_lag": stamp_lag,
                        "queue": queue_max,
                    }
                )
                + "\n"
            ).encode()
        )
        self.rd = self.sock.makefile("rb")
        ok = json.loads(self.rd.readline() or b"{}")
        if ok.get("op") != "ok":
            raise RuntimeError(f"camd refused the subscription: {ok.get('why', ok)}")
        self.info = ok["info"]
        self.sock.settimeout(dead_after)  # no line (a frame or a heartbeat, one every 0.2 s) for this long: the camera is gone
        self.thread = threading.Thread(target=self._run, name="remote-sensor", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            for line in self.rd:
                msg = json.loads(line)
                op = msg.get("op")
                if op == "hb":
                    with self.lock:
                        self.n["heartbeats"] += 1
                elif op == "error":
                    self.error = f"camd: {msg.get('why')}"
                    break
                else:
                    self._frame(msg)
        except (OSError, ValueError) as e:
            if not self.stopped:
                self.error = f"no line from camd for {self.sock.gettimeout()} s ({e!r})"
            return
        if not self.stopped and self.error is None:
            self.error = "camd closed the socket"

    def _frame(self, msg: dict) -> None:
        now = self.clock()
        if self.anchor.update(now, time.monotonic()):
            with self.lock:
                self.n["reanchored"] += 1
            self.last_t = -np.inf
        assert self.anchor.offset is not None  # update() has just anchored it
        t = float(msg["t"]) + self.anchor.offset  # camd's stamp on the host's clock (camd applied the stamp lag already)
        ready = now  # when the host has it
        t = min(max(t, self.last_t), ready)
        self.last_t = t
        px = None if msg.get("px") is None else np.asarray(msg["px"], float)
        if px is not None and self.px_map is not None:
            px = self.px_map(px)
        f = Frame(t, ready, px, NO_TRUTH, d_px=msg.get("d_px"))
        with self.lock:
            self.n["frames"] += 1
            self.n["found"] += px is not None
            self.lat.append(ready - t)
            if len(self.queue) == self.queue.maxlen:
                self.n["dropped_queue"] += 1
            self.queue.append(f)

    # ---- the host's side (as VisionSensor's) ----
    def update(self) -> list[Frame]:
        """The frames that reached the host since the last call, oldest first; raises if the camera (or camd) stopped."""
        if self.error is not None:
            raise RuntimeError(f"camera stopped: {self.error}")
        with self.lock:
            out = list(self.queue)
            self.queue.clear()
        return out

    def spot(self, px, d_px: float) -> None:
        """An outline the host proved the room's (vision/sensor.py VisionSensor.spot, which runs in camd): `px` in the host's pixels, sent in
        camd's (the pixel map's own step undone)."""
        raw = np.asarray(px, float)
        if self.px_map is not None:
            raw = 2 * raw - np.asarray(self.px_map(raw), float)
        try:
            self.sock.sendall((json.dumps({"op": "spot", "px": [round(float(x), 2) for x in raw], "d": round(float(d_px), 2)}) + "\n").encode())
        except OSError:
            pass  # (a dead socket is the reader thread's to report)

    def idle_until(self) -> tuple[float, float]:
        return float("inf"), float("inf")

    def stop(self) -> None:
        self.stopped = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(2.0)

    close = stop

    def wait(self, n: int = 1, timeout: float = 5.0) -> bool:
        """Until n frames are queued or the stream has ended (tools and tests)."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            with self.lock:
                if len(self.queue) >= n:
                    return True
            if self.error is not None:
                break
            time.sleep(1e-3)
        return len(self.queue) >= n

    def report(self) -> dict:
        with self.lock:
            lat = np.asarray(self.lat) * 1e3
            return {**self.n, "lat_ms": {"p50": _pct(lat, 50), "p99": _pct(lat, 99), "max": _pct(lat, 100)}, "error": self.error}


def _pct(a: np.ndarray, p: float) -> float | None:
    return round(float(np.percentile(a, p)), 3) if len(a) else None


def main() -> None:
    ap = argparse.ArgumentParser(description="camd's ball head as the host sees it: the latency report over SECONDS.")
    ap.add_argument("--probe", type=float, required=True, help="s to listen")
    ap.add_argument("--sock", default=str(paths.run_dir() / "camd.sock"))
    ap.add_argument("--f", type=float, default=650.0, help="the lens' focal length, px (hw/camera.py)")
    ap.add_argument("--size", default="1280x960", help="the camera's size, WxH")
    a = ap.parse_args()
    w, h = (int(x) for x in a.size.split("x"))
    s = RemoteSensor(a.sock, DetectorSpec(), a.f, w, h)
    end = time.monotonic() + a.probe
    try:
        while time.monotonic() < end and s.error is None:
            s.update()
            time.sleep(0.05)
    finally:
        s.stop()
    print(json.dumps(s.report(), indent=1))


if __name__ == "__main__":
    main()
