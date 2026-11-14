"""Read-only audit of raw drive feedback, without assuming regular sampling."""
from bisect import bisect_left
from pathlib import Path

from .metrics import CPR, load


def analyze(path: Path, cid: int | None = None) -> dict:
    data = load(path)  # keep the existing raw-capture loader as the compatibility boundary
    frames = [(t, bytes.fromhex(h)) for t, drive, h in data["frames"] if cid is None or drive == cid]
    positions = sorted((t, int.from_bytes(frame[1:7], "big", signed=True)) for t, frame in frames if len(frame) == 8 and frame[0] == 0x31)
    speeds = sorted((t, int.from_bytes(frame[1:3], "big", signed=True)) for t, frame in frames if len(frame) == 4 and frame[0] == 0x32)
    times = [t for t, _ in positions]
    comparisons = []
    for t, rpm in speeds:
        j = bisect_left(times, t)
        if not 0 < j < len(positions):
            continue
        t0, p0 = positions[j - 1]
        t1, p1 = positions[j]
        dt = (t1 - t0) / 1e6
        if 0 < dt <= 0.5:
            comparisons.append({"board_us": t, "drive_rpm": rpm, "position_rpm": (p1 - p0) * 60 / (CPR * dt),
                                "position_interval_s": dt, "quantization_rpm": 60 / (CPR * dt)})
    repeats, longest = 0, 0
    last = None
    for _, speed in speeds:
        repeats = repeats + 1 if speed == last else 1
        longest = max(longest, repeats)
        last = speed
    return {"position_samples": len(positions), "drive_speed_samples": len(speeds),
            "speed_distinct": len({speed for _, speed in speeds}), "longest_identical_speed_run": longest,
            "comparisons": comparisons,
            "method": "0x32 motor RPM versus 0x31 bracketing position difference on board clock; no interpolation or causal diagnosis"}
