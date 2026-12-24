"""camd's ball head over a Unix socket: a subscriber gets one VisionSensor (the host's own detector, on its own tap) and
one JSON line per frame. Lines are newline-separated JSON; the socket is 0600 (run/camd.sock under the state dir).

    -> {"op":"subscribe","head":"ball","spec":{DetectorSpec fields},"f":…,"center":[cx,cy],"stamp_lag":s,"queue":16}
    <- {"op":"ok","info":{…the camera},"clock":"monotonic"}   or {"op":"error","why":…} (recording: the ball head is refused)
    <- {"k","t","ready","px":[u,v]|null,"d_px","conf","mode","lum","det_ms","drop_q","drop_drv","drop_tap"} per frame; {"op":"hb","mono"} every 0.2 s
    -> {"op":"spot","px":[u,v],"d"} an outline the host proved the room's (vision/still.py): left out from then on

The drop counts are cumulative: `drop_drv` the gaps this subscriber saw in the frames' stamps, `drop_tap` those of them camd had and the detector
was too busy to take (the rest never left the camera or camd's grab), `drop_q` detected frames the socket was too slow for.

Closing the socket unsubscribes. The first subscriber switches camd to the ball profile; the last one leaving switches it back.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import socket
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from core import durable, paths

from . import camd_seconds
from .camd import Busy, Camd
from .detect import Detector, DetectorSpec
from .lines import send
from .sensor import VisionSensor

if TYPE_CHECKING:
    from hw.camera import Camera

HB_S = 0.2  # s: a heartbeat when no frame came (the client's liveness)
QUEUE = 16  # frames a subscriber may fall behind before the oldest is dropped (the request's "queue" overrides)


class UdsServer:
    def __init__(self, camd: Camd, path: str):
        self.camd, self.path = camd, path
        self.lock = threading.Lock()  # guards the subscriber count and the profile it drives
        self.subs = 0

    def serve(self) -> None:
        srv, new = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM), self.path + ".new"
        with contextlib.suppress(FileNotFoundError):
            os.unlink(new)
        srv.bind(new)
        os.chmod(new, 0o600)
        srv.listen(8)
        durable.replace_path(new, self.path, fullsync=False)  # (at its name only now: whoever finds the file is let in)
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=self._client, args=(conn,), daemon=True, name="uds").start()

    def _client(self, conn: socket.socket) -> None:
        with conn:
            try:
                with conn.makefile("rb") as rd:
                    req = json.loads(rd.readline() or b"{}")
            except ValueError:
                return send(conn, {"op": "error", "why": "not JSON"})
            if req.get("op") != "subscribe" or req.get("head") != "ball":
                return send(conn, {"op": "error", "why": "subscribe to head ball"})
            with self.camd.lock:
                recording = self.camd.rec is not None
            if recording:
                return send(conn, {"op": "error", "why": "recording"})
            with self.lock:
                if self.subs == 0:
                    try:
                        self.camd.set_profile("ball")
                    except Busy:
                        return send(conn, {"op": "error", "why": "recording"})
                self.subs += 1
            tap = self.camd.tap()
            sensor = None
            try:
                sensor = self._sensor(req, tap)
                threading.Thread(target=camd_seconds.log, args=(sensor,), daemon=True, name="ball-seconds").start()
                send(conn, {"op": "ok", "info": self.camd.src.info, "clock": "monotonic"})
                self._pump(conn, sensor, tap)
            except (OSError, ValueError, KeyError, TypeError) as e:
                try:
                    send(conn, {"op": "error", "why": repr(e)})
                except OSError:
                    pass  # client already closed the socket (#1223)
            finally:
                if sensor is not None:
                    sensor.stop()
                self.camd.untap(tap)
                with self.lock:
                    self.subs -= 1
                    if self.subs == 0:
                        try:
                            self.camd.set_profile("board")
                        except Busy:
                            pass  # a recording started meanwhile: it keeps the ball profile (the next subscriber sees it)

    @staticmethod
    def _sensor(req: dict, tap) -> VisionSensor:
        f, (cx, cy) = float(req["f"]), req["center"]
        w, h = tap.info["size"]
        queue = int(req.get("queue", QUEUE))
        cam = cast("Camera", SimpleNamespace(f=f, w=w, h=h))  # the detector and the sensor read only these three
        det = Detector(DetectorSpec(**req.get("spec", {})), f, (float(cx), float(cy)))
        return VisionSensor(tap, cam, det, None, float(req.get("stamp_lag", 0.0)), queue, keep=queue)

    def _pump(self, conn: socket.socket, sensor: VisionSensor, tap) -> None:
        k, last, got = 0, time.monotonic(), bytearray()
        while True:
            for msg in incoming(conn, got):
                if msg.get("op") == "spot":
                    sensor.spot(msg["px"], float(msg["d"]))
            try:
                frames = sensor.update()
            except RuntimeError as e:  # the camera died: the client is told, then the socket closes
                return send(conn, {"op": "error", "why": str(e)})
            if not frames:
                if time.monotonic() - last >= HB_S:
                    send(conn, {"op": "hb", "mono": time.monotonic()})
                    last = time.monotonic()
                sensor.wait(1, timeout=HB_S)
                continue
            last = time.monotonic()
            by_frame = {id(f): d for f, d in list(sensor.log)}
            for f in frames:
                d = by_frame.get(id(f))
                send(
                    conn,
                    {
                        "k": k,
                        "t": f.t,
                        "ready": f.ready,
                        "px": None if f.px is None else [float(f.px[0]), float(f.px[1])],
                        "d_px": f.d_px,
                        "conf": None if d is None else d.conf,
                        "mode": None if d is None else d.mode,
                        "lum": (f.det or {}).get("lum"),
                        "det_ms": (f.det or {}).get("det_ms"),
                        "drop_q": sensor.n["dropped_queue"],
                        "drop_drv": sensor.n["dropped_driver"],
                        "drop_tap": tap.skipped,
                    },
                )
                k += 1


def incoming(conn: socket.socket, got: bytearray):
    """The whole lines the client has sent since the last call, without waiting; `got` keeps a part of one."""
    while select.select([conn], [], [], 0)[0]:
        if not (chunk := conn.recv(4096)):
            break  # (gone: the next send says so)
        got += chunk
    while (end := got.find(b"\n")) >= 0:
        line, got[: end + 1] = bytes(got[:end]), b""
        yield json.loads(line)


def start(camd: Camd) -> None:
    """The ball head's socket (run/camd.sock under the state dir, 0600) on its own thread."""
    threading.Thread(
        target=UdsServer(camd, str(paths.run_dir() / "camd.sock")).serve, daemon=True, name="uds-serve"
    ).start()
