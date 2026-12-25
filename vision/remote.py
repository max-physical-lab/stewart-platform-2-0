"""RemoteSensor: the host's view of camd's ball head (vision/camd_uds.py). The same interface as VisionSensor (update, idle_until,
stop, wait, report, stamp), with the detection done in camd: the host receives one line per frame, not the pixels.

Why detections and not frames: 147 MB/s of gray frames at 120 fps would cost the host more to copy than to detect, and
the detector on the host would take the GIL from the 800 Hz tick (host/served/rtrun.py). The prior stays with the detector (it is
VisionSensor's, inside camd). Decoys need the host's pose, so this sensor has none: a dark ball is told from the room by its size
(vision/cli.py ball_gate).

`lazy=True` (the host's): no subscription at rest. camd's first subscriber switches the camera to the 120 fps ball profile, which at rest
costs the felix host about 0.77 core (#550): `acquire()` subscribes on a thread of its own (camd reopens the camera at the ball rate before it
answers: seconds the host's tick never waits for), `release()` unsubscribes when the last holder lets go, and `phase` says where it is
(idle, opening, live).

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
from .lines import send
from .sensor import NO_TRUTH
from core import paths


SUBSCRIBE_S = 5.0  # s: camd's answer to a subscription (it has the camera at the ball profile before it answers)
DEAD_AFTER_S = 0.5  # s without a line (a frame or a heartbeat, one every 0.2 s): the camera is gone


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
        dead_after: float = DEAD_AFTER_S,
        lazy: bool = False,
    ):
        self.clock, self.px_map, self.stamp_lag = clock or time.monotonic, px_map, stamp_lag
        self.anchor, self.last_t = Anchor(), -np.inf
        self.queue: deque[Frame] = deque(maxlen=queue_max)
        self.came = threading.Event()  # set while the queue holds a frame: who waits for the next one waits on it
        self.lock = threading.Lock()
        self.error: str | None = None
        self.stopped = False
        self.n = dict(frames=0, found=0, reanchored=0, heartbeats=0, dropped_queue=0, opened=0)
        self.lat: deque[float] = deque(maxlen=1000)  # ready − t, s
        self.path, self.dead_after, self.lazy = sock, dead_after, lazy
        self.hello = {
            "op": "subscribe",
            "head": "ball",
            "spec": dataclasses.asdict(spec),
            "f": f,
            "center": [w / 2, h / 2],
            "stamp_lag": stamp_lag,
            "queue": queue_max,
        }
        self.gen = 0  # the connection's number: a reader of an older one says nothing
        self.sock: socket.socket | None = None
        self.rd = None
        self.thread: threading.Thread | None = None
        self.info: dict = {}
        self.wants = 0  # the holders of a lazy subscription (acquire/release)
        self.opening = False
        self.open_error: str | None = (
            None  # why the last open failed (acquire's thread): the holder's to read, never the tick's fault
        )
        self.flowing = False  # a frame has come on this connection
        self.t_open = 0.0
        self.timing: dict[str, float] = {}  # the last open: ok_s (camd's answer) and first_frame_s, s
        if not lazy:
            self.wants = 1
            self._connect()  # (as it always was: the constructor connects, a refusal raises)

    # ---- the subscription ----
    @property
    def phase(self) -> str:
        """idle (no subscription: nobody asked), opening (asked: camd has not sent a frame yet), live."""
        with self.lock:
            return self._phase()

    def _phase(self) -> str:
        if self.sock is None:
            return "opening" if self.opening else "idle"
        return "live" if self.flowing or not self.lazy else "opening"

    def _connect(self) -> None:
        """Connect and subscribe: camd answers once the camera runs at the ball profile. Raises (OSError, RuntimeError) when it cannot; a
        holder gone meanwhile (release, stop) leaves nothing open."""
        t0 = time.monotonic()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(SUBSCRIBE_S)
            sock.connect(self.path)
            send(sock, self.hello)
            rd = sock.makefile("rb")
            ok = json.loads(rd.readline() or b"{}")
            if ok.get("op") != "ok":
                raise RuntimeError(f"camd refused the subscription: {ok.get('why', ok)}")
            info = ok["info"]
            sock.settimeout(self.dead_after)  # no line for this long: the camera is gone
        except BaseException:
            sock.close()
            raise
        with self.lock:
            self.opening = False  # (in one section with what came of it: the next holder has it, or opens one)
            if self.stopped or self.wants == 0:  # (let go while it opened)
                sock.close()
                return
            self.gen += 1
            self.sock, self.rd, self.info, self.flowing = sock, rd, info, False
            self.t_open, self.timing = t0, {"ok_s": round(time.monotonic() - t0, 3)}
            self.n["opened"] += 1
            self.thread = threading.Thread(
                target=self._run, args=(self.gen, sock, rd), name="remote-sensor", daemon=True
            )
            self.thread.start()

    def acquire(self) -> None:
        """One more holder of the subscription (a ball run): opened on a thread of its own, never waited for here (`phase`, `open_error`)."""
        with self.lock:
            if self.stopped:
                raise RuntimeError("the camd sensor is closed")
            self.wants += 1
            if self.sock is not None or self.opening:
                return
            self.opening, self.open_error = True, None
        threading.Thread(target=self._open, name="remote-open", daemon=True).start()

    def _open(self) -> None:
        try:
            self._connect()
        except Exception as e:  # noqa: BLE001 the holder's to read, whatever it is: unsaid, the phase would stay "opening"
            with self.lock:
                self.opening, self.open_error = False, f"{type(e).__name__}: {e}"

    def release(self) -> None:
        """A holder lets go; the last one's unsubscribes (camd takes the camera back to the board profile). Never waits."""
        with self.lock:
            self.wants = max(0, self.wants - 1)
            sock = None if self.wants else self._leave()
        _close(sock)

    def _leave(self) -> socket.socket | None:
        """The connection given up and what came on it forgotten (its reader, an older generation, is told nothing) -> its
        socket, to be closed once the lock is let go. Under self.lock, in the section that decided it: a holder that came in
        between would count on a connection about to be closed."""
        self.gen += 1
        sock, self.sock, self.rd, self.flowing = self.sock, None, None, False
        self._emptied()
        self.anchor, self.last_t, self.error = Anchor(), -np.inf, None
        return sock

    def _run(self, gen: int, sock: socket.socket, rd) -> None:
        """The reader of connection `gen`: once it is not the current one (released, stopped) it says nothing."""
        try:
            for line in rd:
                if gen != self.gen:
                    return
                msg = json.loads(line)
                op = msg.get("op")
                if op == "hb":
                    with self.lock:
                        self.n["heartbeats"] += 1
                elif op == "error":
                    self._failed(gen, f"camd: {msg.get('why')}")
                    return
                else:
                    self._frame(msg, gen)
        except (OSError, ValueError) as e:
            self._failed(gen, f"no line from camd for {sock.gettimeout()} s ({e!r})")
            return
        self._failed(gen, "camd closed the socket")

    def _failed(self, gen: int, why: str) -> None:
        with self.lock:
            if gen == self.gen and not self.stopped and self.error is None:
                self.error = why

    def _frame(self, msg: dict, gen: int) -> None:
        now = self.clock()
        if self.anchor.update(now, time.monotonic()):
            with self.lock:
                self.n["reanchored"] += 1
            self.last_t = -np.inf
        assert self.anchor.offset is not None  # update() has just anchored it
        t = (
            float(msg["t"]) + self.anchor.offset
        )  # camd's stamp on the host's clock (camd applied the stamp lag already)
        ready = now  # when the host has it
        t = min(max(t, self.last_t), ready)
        self.last_t = t
        px = None if msg.get("px") is None else np.asarray(msg["px"], float)
        if px is not None and self.px_map is not None:
            px = self.px_map(px)
        det = {k: msg.get(k) for k in ("mode", "lum", "det_ms", "drop_q", "drop_drv", "drop_tap")}
        f = Frame(t, ready, px, NO_TRUTH, d_px=msg.get("d_px"), conf=msg.get("conf"), det=det)
        with self.lock:
            if gen != self.gen:
                return
            if not self.flowing:
                self.flowing = True
                self.timing["first_frame_s"] = round(time.monotonic() - self.t_open, 3)
            self.n["frames"] += 1
            self.n["found"] += px is not None
            self.lat.append(ready - t)
            if len(self.queue) == self.queue.maxlen:
                self.n["dropped_queue"] += 1
            self.queue.append(f)
            self.came.set()

    # ---- the host's side (as VisionSensor's) ----
    def update(self) -> list[Frame]:
        """The frames that reached the host since the last call, oldest first; raises if the camera (or camd) stopped."""
        if self.error is not None:
            raise RuntimeError(f"camera stopped: {self.error}")
        with self.lock:
            out = list(self.queue)
            self._emptied()
        return out

    def _emptied(self) -> None:
        self.queue.clear()
        self.came.clear()

    def spot(self, px, d_px: float) -> None:
        """An outline the host proved the room's (vision/sensor.py VisionSensor.spot, which runs in camd): `px` in the host's pixels, sent in
        camd's (the pixel map's own step undone)."""
        sock = self.sock
        if sock is None:  # (no subscription: nothing to tell)
            return
        px = raw = np.asarray(px, float)
        if self.px_map is not None:
            for _ in range(
                4
            ):  # (a lens has no closed inverse; each step leaves a few percent of the error: its local slope)
                raw = raw + (px - np.asarray(self.px_map(raw), float))
        try:
            send(sock, {"op": "spot", "px": [round(float(x), 2) for x in raw], "d": round(float(d_px), 2)})
        except OSError:
            pass  # (a dead socket is the reader thread's to report)

    def idle_until(self) -> tuple[float, float]:
        return float("inf"), float("inf")

    def stop(self) -> None:
        """The session's end: unsubscribed for good (a later acquire is refused)."""
        with self.lock:
            self.stopped = True
            thread, sock = self.thread, self._leave()
        _close(sock)
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(2.0)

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
            return {
                **self.n,
                "phase": self._phase(),
                "wants": self.wants,
                "open_error": self.open_error,
                "open_s": dict(self.timing),
                "lat_ms": {"p50": _pct(lat, 50), "p99": _pct(lat, 99), "max": _pct(lat, 100)},
                "error": self.error,
            }


def _close(sock: socket.socket | None) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)  # (its reader may be blocked in a read)
    except OSError:
        pass
    sock.close()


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
