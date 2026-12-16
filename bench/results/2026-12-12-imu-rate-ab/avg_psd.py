"""I1 acceptance: the plate still (drives released), the ESP's stream read for SECS under each condition, then the noise density (Welch) of the
accelerometer and gyro by band, the line stamps' spacing, and the ESP's counts.

PYTHONPATH=. SP2_STATE_DIR=~/sp2-state uv run python bench/results/2026-12-12-imu-rate-ab/avg_psd.py <hub> <out file>
A condition is (name, the `imu cfg` words, avg): the stream is 200 lines/s in all of them."""

import json
import sys
import time

import numpy as np
from scipy.signal import welch

from host.client.api import Client
from host.client.cli import hub_url
from host.sense import imumount as IM

SECS = 40.0
CONDS = (
    ("avg1", "1 1 3", 1),
    ("avg5", "1 1 3", 5),
    ("avg5+adlpf3(41Hz)", "1 1 3 3", 5),
    ("avg5+adlpf2(92Hz)", "1 1 3 2", 5),
    ("avg1+adlpf3(41Hz)", "1 1 3 3", 1),
)
BANDS = ((0.5, 5.0), (5.0, 20.0), (20.0, 50.0), (50.0, 100.0))  # Hz; the stream's Nyquist is 100


def esp(c, text, wait=1.0):
    got = c.ask({"type": "esp", "action": "send", "text": text, "wait": wait}, timeout=8.0) or {}
    return [ln["text"] for ln in got.get("lines", [])]


def capture(c, secs):
    lines, last, t0 = [], -1, time.monotonic()
    while time.monotonic() - t0 < secs:
        got = c.ask({"type": "esp", "action": "lines", "n": 1024}, timeout=5.0) or {}
        for ln in got.get("lines", []):
            if last < 0 or 0 < (ln["seq"] - last) % 65536 < 32768:
                last = ln["seq"]
                lines.append((ln["seq"], ln["text"]))
        time.sleep(0.25)
    return lines


def analyse(lines, cfg):
    rows = [(s, IM.parse(t, cfg)) for s, t in lines if t.startswith("imu ") and not t.startswith("imu none")]
    rows = [(s, p) for s, p in rows if p is not None]
    seq = np.array([s for s, _ in rows])
    f = np.array([p[0] for _, p in rows])  # g
    w = np.array([p[1] for _, p in rows])  # rad/s
    ts = np.array([p[3] for _, p in rows])
    dts = np.diff(ts) % 100.0
    fs = 1.0 / np.median(dts)
    gaps = int(((np.diff(seq) % 65536) - 1).sum())
    out = {
        "lines": len(rows),
        "fs_hz": round(float(fs), 3),
        "dt_ms": {
            "median": round(float(np.median(dts)) * 1e3, 3),
            "p99": round(float(np.percentile(dts, 99)) * 1e3, 3),
            "max": round(float(dts.max()) * 1e3, 3),
        },
        "gaps": gaps,
    }
    for name, x, unit in (("accel", f, "ug/rtHz"), ("gyro", np.degrees(w), "mdps/rtHz")):
        fr, p = welch(x - x.mean(0), fs, nperseg=min(len(x), 512), axis=0)
        sc = 1e6 if name == "accel" else 1e3
        bands = []
        for lo, hi in BANDS:
            b = (fr >= lo) & (fr < hi)
            bands.append({"hz": [lo, hi], unit: [round(float(np.sqrt(p[b, j].mean()) * sc), 2) for j in range(3)]})
        out[name] = bands
        out[name + "_rms"] = [round(float(x[:, j].std() * sc), 2) for j in range(3)]
    return out


def main():
    hub, outp = sys.argv[1], sys.argv[2]
    c = Client(hub_url(hub), who="imu-avg-psd")
    c.claim()
    res = []
    try:
        for name, cfgwords, avg in CONDS:
            esp(c, "imu 0")
            a = esp(c, f"imu cfg {cfgwords}")
            b = esp(c, f"imu avg {avg}")
            r = esp(c, "imu 200")
            time.sleep(1.5)
            n0 = esp(c, "counts")
            lines = capture(c, SECS)
            n1 = esp(c, "counts")
            cfg = IM.parse_cfg(next((x for x in a if x.startswith("ok imu accel=")), "")) or IM.Range(1, 1, 3)
            row = {"cond": name, "said": a + b + r, "counts": [n0, n1]} | analyse(lines, cfg)
            res.append(row)
            print(
                json.dumps({k: row[k] for k in ("cond", "lines", "fs_hz", "gaps", "dt_ms", "accel_rms", "gyro_rms")}),
                flush=True,
            )
            json.dump(res, open(outp, "w"), indent=1)
    finally:
        esp(c, "imu 0")
        esp(c, "imu cfg 1 1 3")
        c.close()


if __name__ == "__main__":
    main()
