"""The Stream's response on the live session (a study; wall-clock bound, so run it
on oscar: SP2_LOCAL=1 sh tools/rtf.sh uv run python -m host.streamlat): a
page's slider swept at `hz` events a second, each target sent as a page would ({type: stream}), the session on its own thread
with the wall's child process (host/wallgate.py) as the server runs it.

Latency: the event sent → the certified pose handed to the host's motion
(Motion.stream; its next tick moves the setpoint), matched to the target it
answers. Real time: the frames' rt (simulated s per wall s) while it streams.
Not counted: the page's network and frame playout.

  uv run python -m host.streamlat [-s seconds] [--hz 60] [--amp 20] [--axis 1] [--idle] [-o out.json]
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

from balance.plant import ASSETS

from .live import Live


def run(seconds: float, hz: float, amp: float, axis: int, period: float = 2.0, idle: bool = False) -> dict:
    rig = json.loads((ASSETS / "rig.json").read_text())
    frames: list = []
    live = Live(rig, frames.append, powered=True, seed=0, background=True)
    live.gate.watch(True)
    live.start()
    handed: list = []  # (wall s, pose) as the motion takes it
    plain = live.motion.stream

    def stream(pose):
        handed.append((time.perf_counter(), np.array(pose, float)))
        plain(pose)
    live.motion.stream = stream
    home = np.array(live.hello()["home"], float)
    try:
        live.command({"type": "mode", "mode": "balance"}, page=1)  # home first (certified), then Stream there
        time.sleep(4.0)
        live.command({"type": "mode", "mode": "stream"}, page=1)
        time.sleep(1.0)
        frames.clear()
        sent: list = []
        t0 = time.perf_counter()
        n = 0 if idle else int(seconds * hz)  # idle: the same session, no slider (its rt the baseline)
        for k in range(n):
            target = home.copy()
            target[axis] += amp * math.sin(2 * math.pi * k / hz / period)
            target = np.round(target, 6)
            sent.append((time.perf_counter(), target))
            live.command({"type": "stream", "pose": target.tolist()}, page=1)
            time.sleep(max(0.0, t0 + (k + 1) / hz - time.perf_counter()))
        time.sleep(seconds if idle else 1.0)
    finally:
        live.stop()
    lat, matched = [], 0
    for t_hand, pose in handed:  # each handed pose answers the latest target it equals, sent before it
        for t_sent, target in reversed(sent):
            if t_sent <= t_hand and np.allclose(pose, target, atol=1e-9):
                lat.append(t_hand - t_sent)
                matched += 1
                break
    rt = [f["sim"]["rt"] for f in frames if f.get("type") == "frame" and f.get("sim", {}).get("rt") is not None]
    ms = np.array(lat) * 1e3
    pct = lambda a, q: float(np.percentile(a, q)) if len(a) else None  # noqa: E731
    return {"idle": idle, "events": len(sent), "handed": len(handed), "matched": matched, "hz": hz, "amp": amp, "axis": axis,
            "latency_ms": {"p50": pct(ms, 50), "p90": pct(ms, 90), "p99": pct(ms, 99), "max": pct(ms, 100)},
            "rt": {"min": min(rt, default=None), "p1": pct(rt, 1), "p50": pct(rt, 50), "n": len(rt)}}


def main() -> None:
    a = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    a.add_argument("-s", "--seconds", type=float, default=20.0)
    a.add_argument("--hz", type=float, default=60.0)
    a.add_argument("--amp", type=float, default=20.0)
    a.add_argument("--axis", type=int, default=1)
    a.add_argument("--idle", action="store_true", help="no slider: the session's rt alone")
    a.add_argument("-o", "--out", default="design/out/streamlat.json", help="the output JSON file (not a directory)")
    o = a.parse_args()
    r = run(o.seconds, o.hz, o.amp, o.axis, idle=o.idle)
    Path(o.out).parent.mkdir(parents=True, exist_ok=True)
    Path(o.out).write_text(json.dumps(r, indent=1))
    print(json.dumps(r, indent=1))


if __name__ == "__main__":
    main()
