"""Where the real limits are: the 500 kbit/s wire, the drive's frame service, and the read path. No-load, attended.

    uv run python -m bench.limits [--port ...] [--id 3] [--only bus,drive,read,region]

bus:    constant-target F5 stream at rising rates -> frames the G474 really puts on the wire (FDCAN SOF timestamps), refusals, errors.
drive:  constant-speed ramp at rising F5 rates, no reads except a few -> does the drive consume every frame? (speed ratio, lag growth)
read:   board-timed back-to-back 0x31 polls (bridge `P`) -> reads per second the drive answers, latency distribution.
region: F5 rate x read rate grid -> consumption ratio and reply rate: the usable (control, observe) region."""
from __future__ import annotations

import argparse
import glob
import json
import time
from pathlib import Path

import numpy as np

from .bridge import Bridge
from .jog import Rig
from .servo import F5_MAX_SPEED, Servo

OUT = Path(__file__).resolve().parent.parent / "design" / "out" / "bench-lab"
CPD = 16 * 16384 / 360.0  # motor counts per output degree


def synced(rig: Rig, cid: int) -> tuple[Servo, int]:
    t = rig.lab.begin("manual")
    if t is None:
        raise SystemExit("device busy")
    try:
        rig._act(cid, "enable", None, t)
    finally:
        rig.lab.finish(t)
    s = rig.servos[cid]
    p = s.pos()
    if p is None:
        raise SystemExit("no position reply")
    return s, p


def stream(br: Bridge, cid: int, hz: float, targets: list[int], secs: float, sink=None) -> dict:
    """Run a board-timed stream of `targets` (one per period); host keeps the ring ~100 ms ahead. Returns the final stats."""
    per = round(1e6 / hz)
    n = min(len(targets), int(secs * 1e6 / per) + 1)
    br.stream_arm(cid, per, F5_MAX_SPEED)
    k = 0
    while k < min(n, 12 * 6):
        k += br.stream_push(targets[k:k + 12])[1]
    t0 = time.monotonic()
    br.stream_go()
    while time.monotonic() - t0 < secs + 0.05:
        ahead = k - (time.monotonic() - t0) * hz
        if k < n and ahead < 0.15 * hz + 24:
            k += br.stream_push(targets[k:k + 12])[1]
            continue
        if sink:
            sink()
        time.sleep(0.004)
    if k >= n:
        br.stream_end()
    return br.stream_stop()


def test_bus(rig: Rig, cid: int, rates) -> list[dict]:
    s, p0 = synced(rig, cid)
    res = []
    for hz in rates:
        st = stream(rig.br, cid, hz, [p0] * 100000, 2.0)
        w = st["wire"].get("b1", {})
        rate = 1e6 / w["mean_us"] if w else 0
        bus = (rig.br.bus_states() or [None])[0]  # no S reply from the bridge: recorded as None
        alive = s.enabled()
        res.append({"cmd_hz": hz, "wire_hz": rate, "wire_min_us": w.get("min_us"), "wire_max_us": w.get("max_us"), "refused": st["refused"],
                    "aborts": st["aborts"], "tec_max": st["tec_max"], "underruns": st["underruns"], "bus": bus, "drive_enabled": alive})
        print("bus", res[-1])
        time.sleep(0.5)
    return res


def ramp_run(rig: Rig, cid: int, hz: float, read_hz: float, v_deg: float, secs: float = 4.0) -> dict:
    """F5 ramp at hz (output deg/s v_deg), board-polled 0x31 at read_hz; returns consumption ratio and read stats."""
    s, p0 = synced(rig, cid)
    br = rig.br
    step = v_deg * CPD / hz
    targets = [p0 + round(step * k) for k in range(int(secs * hz) + 2)]
    cap = br.capture()
    if read_hz:
        br.poll(cid, s.frame(0x31), max(500, round(1e6 / read_hz)), int(secs * read_hz * 1.2) + 5)
    st = stream(br, cid, hz, targets, secs)
    br.poll_stop(cid, s.frame(0x31))
    br.end_capture()
    pos = [(t, int.from_bytes(bytes.fromhex(h)[1:7], "big", signed=True)) for t, i, h in cap.frames if i == cid and h.upper().startswith("31")]
    out = {"cmd_hz": hz, "read_hz_set": read_hz, "replies": len(pos), "reply_hz": len(pos) / secs, "refused": st["refused"], "tec_max": st["tec_max"]}
    if len(pos) >= 6:
        t = (np.array([x[0] for x in pos]) - pos[0][0]) / 1e6
        p = np.array([x[1] for x in pos], float)
        sel = t > 0.6
        slope = np.polyfit(t[sel], p[sel], 1)[0] if sel.sum() > 4 else np.nan
        out["speed_ratio"] = float(slope / (v_deg * CPD))
    time.sleep(0.5)
    return out


def test_read(rig: Rig, cid: int, secs: float = 3.0) -> dict:
    s, _ = synced(rig, cid)
    br = rig.br
    cap = br.capture()
    br.poll(cid, s.frame(0x31), 400, int(secs * 2500))
    time.sleep(secs)
    br.poll_stop(cid, s.frame(0x31))
    br.end_capture()
    fr = [t for t, i, h in cap.frames if i == cid]
    res = {"replies": len(fr), "reply_hz": len(fr) / secs, "timeouts": len(cap.timeouts)}
    print("read", res)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--id", type=int, default=3)
    ap.add_argument("--only", default="bus,read,drive,region")
    a = ap.parse_args()
    rig = Rig(a.port or sorted(glob.glob("/dev/cu.usbmodem*"))[0], 16.0)
    try:
        rig.scan()
        only, out = set(a.only.split(",")), {}
        if "bus" in only:
            out["bus"] = test_bus(rig, a.id, [1000, 2000, 3000, 3500, 4000, 4500, 5000])
        if "read" in only:
            out["read"] = test_read(rig, a.id)
        if "drive" in only:
            out["drive"] = [ramp_run(rig, a.id, hz, 20, 30.0) for hz in (500, 800, 900, 1000, 1100, 1250, 1600, 2000, 3000)]
            for r in out["drive"]:
                print("drive", r)
        if "region" in only:
            out["region"] = []
            for hz in (500, 700, 800, 900, 1000):
                for rd in (0, 50, 100, 200, 400):
                    r = ramp_run(rig, a.id, hz, rd, 30.0)
                    out["region"].append(r)
                    print("region", r)
    finally:
        rig.stop_all()  # every drive braked, also when a run raised
    path = OUT / f"limits-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(out, indent=1, default=float))
    print("saved", path)


if __name__ == "__main__":
    main()
