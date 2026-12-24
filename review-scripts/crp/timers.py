"""How long after its last good frame a ball trial ends, by the product's own timers: a fake camd on a socket (120 frames/s), the real RemoteSensor and
RealSensor, the tick's camera poll at SYNC_HZ and the watchdog's pass at WATCH_HZ, each on a thread of its own as in the hub. No machine and no daemon.
    python review-scripts/crp/timers.py CASE N        CASE: closes | silent | beats (heartbeats go on, the frames do not)
Prints per case the percentiles, ms after the last frame camd sent: the fault told, the mode stopped, the trial over."""

import json
import os
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.served import reallive, realhold, realmodes, realsensor, rtrun
from host.served.realsensor import RealSensor
from host.session.host import Hold as HoldMode
from tests.livestub import host_stub, real_live, runner_stub, session_stub
from vision.camd_uds import HB_S
from vision.detect import DetectorSpec
from vision.remote import RemoteSensor

GIVE_UP_S = 3.0


class Camd:
    """One subscriber, a frame every 1/120 s until `lose`; then nothing, its socket closed, or heartbeats only."""

    def __init__(self, case: str):
        self.case, self.lost, self.last = case, threading.Event(), 0.0
        self.path = os.path.join(tempfile.mkdtemp(), "c.sock")
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(4)
        self.done = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        conn, _ = self.srv.accept()
        try:
            conn.makefile("rb").readline()
            conn.sendall(json.dumps({"op": "ok", "info": {"size": [1280, 960]}, "clock": "monotonic"}).encode() + b"\n")
            k = 0
            while not self.lost.is_set():
                self.last = now = time.monotonic()
                conn.sendall((json.dumps({"k": k, "t": now, "ready": now, "px": [100.0, 50.0], "d_px": 20.0, "conf": 0.9, "mode": "track"}) + "\n").encode())
                k += 1
                self.lost.wait(1 / 120)
            while self.case == "beats" and not self.done.wait(HB_S):
                conn.sendall(b'{"op": "hb"}\n')
            if self.case == "silent":
                self.done.wait()
        except OSError:
            pass
        conn.close()


class Balancing:
    label = "balance"

    def __init__(self):
        self.seen = 0

    def frame(self, f, host) -> None:
        self.seen += 1


def once(case: str, rng) -> dict:
    camd, balance = Camd(case), Balancing()
    rs = RealSensor(RemoteSensor(camd.path, DetectorSpec(), 650.0, 1280, 960, lazy=True, queue_max=64), cast(Any, None), time.monotonic)
    host = host_stub(mode=balance, setpoint=None)
    host.frame = lambda f: host.mode.frame and host.mode.frame(f, host)
    runner = runner_stub(host=host, sensor=rs, log=SimpleNamespace(add=lambda *a, **k: None))
    live: Any = real_live(None, lambda m: None)
    live.session = session_stub(host=host, runner=runner, log=runner.log)
    live.spec = SimpleNamespace(kind="real")
    host.power = "on"
    trial = live.trials.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
    live.trials.mark, live.trials.sig, live.trials.camera = runner.mark(), "sig", rs.hold()
    at, stop = {}, threading.Event()

    def every(hz, what):
        while not stop.is_set():
            what()
            stop.wait(1 / hz)

    def tick():
        with runner.lock:
            realsensor.poll_sensor(runner, rs)
            if rs.fault is not None:
                at.setdefault("fault", time.monotonic())
            if isinstance(host.mode, HoldMode):
                at.setdefault("stopped", time.monotonic())

    def look():
        realhold.watch(live)
        if live.trials.trial is not trial:
            at.setdefault("over", time.monotonic())

    threads = [threading.Thread(target=every, args=a) for a in ((rtrun.SYNC_HZ, tick), (reallive.WATCH_HZ, look))]
    for t in threads:
        t.start()
    while balance.seen < 5:
        time.sleep(0.002)
    time.sleep(float(rng.uniform(0, 0.2)))  # (any phase of the watchdog, the poll and the heartbeat)
    camd.lost.set()
    end = time.monotonic() + GIVE_UP_S
    while "over" not in at and time.monotonic() < end:
        time.sleep(0.002)
    stop.set()
    camd.done.set()
    for t in threads:
        t.join()
    rs.close()
    return {k: (v - camd.last) * 1e3 for k, v in at.items()}


def main() -> None:
    case, n = sys.argv[1], int(sys.argv[2])
    realmodes.finish_trial = lambda *a, **k: None  # (the verdict and the recording: files, after the end)
    rng = np.random.default_rng(1)
    got = [once(case, rng) for _ in range(n)]
    for what in ("fault", "stopped", "over"):
        v = [g[what] for g in got if what in g]
        said = "p0 {:.0f} p50 {:.0f} p95 {:.0f} max {:.0f}".format(*np.percentile(v, [0, 50, 95, 100])) if v else f"never within {GIVE_UP_S:g} s"
        print(f"{case:7s} {what:8s} {len(v)} of {n}: ms after the last frame {said}", flush=True)


if __name__ == "__main__":
    main()
