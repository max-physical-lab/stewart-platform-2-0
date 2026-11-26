"""How evenly each drive's position is read: the emulated G474 (the C core, hardened, TX FIFO 3 deep: host/emu/rig.py), or recorded runs.

    uv run python -m bench.read_cadence [seconds=10] [seed=3]       (a few wall seconds per sim second: run it with tools/run.sh)
    env CFLAGS=-DFW_FLAG_EVERY=5 uv run python -m bench.read_cadence  (the beat arm: every position read on a fixed 10 ms beat)
    uv run python -m bench.read_cadence <run.npz> [<run.npz> ...]    (ident.log Run files, e.g. bench.hang_hunt record: the real board)

Both hand ident/reads.py the same per-tick series of a drive's G474 stamp, so the two rhythms are one function's output. The emulated machine is
booted (on, at pose 0) by a stand-in host that goes on streaming the 800 Hz TARGETs; every new position reading (the core's `t_read` of a leg) is
a sample. Prints per leg and pooled: median / p99 / std of the interval, mean Hz, and the share of intervals that alternate short/long (the real
board's 12/24 ms pattern, docs/hardware/controller-g474.md §5), the longest gap, and the bus load. The build flags decide the schedule: the
shared library is built per CFLAGS (host/emu/lib.py).
"""
from __future__ import annotations

import sys

import numpy as np

from host.emu import rig as R
from ident import reads
from ident.log import Run

SETTLE = 1.0  # s of the stream before the first sample


def measure(seconds: float = 10.0, seed: int = 3, rig: R.Rig | None = None) -> tuple[list[np.ndarray], list[float], list[float]]:
    """Per leg the spacing (ms) of the new position reads over `seconds` of the stream, and each bus's frames/s and wire busy share."""
    rig = rig or R.build(seed, "crude", booted=True)
    w, app, g = rig.world, rig.app, rig.ghost
    assert g is not None
    R.run_to(rig, w.p.t + SETTLE, g)
    t0, n0, stamps = w.p.t, len(w.wlog), [[] for _ in range(6)]
    while w.p.t < t0 + seconds:
        R.run_to(rig, w.p.t + R.STREAM, g)
        for i in range(6):
            stamps[i].append(app.get(4, i))
    print(f"port TX FIFO full (frames refused): {int(app.count(20))}")
    frames = [sum(1 for t, k, nb in w.wlog[n0:] if k == bus) / seconds for bus in (0, 1)]
    busy = [sum((47 + 8 * nb) * 1.15 / 500e3 for t, k, nb in w.wlog[n0:] if k == bus) / seconds for bus in (0, 1)]
    return [reads.intervals_ms(np.array(x)) for x in stamps], frames, busy


def report(res) -> None:
    d, frames, busy = res
    for i, x in enumerate(d):
        print(" ", reads.line(f"leg {i}", x), f"max {x.max():6.1f}" if len(x) else "")
    allx = np.concatenate(d) if d else np.zeros(0)
    print(" ", reads.line("all  ", allx))
    if frames is not None:
        print(f"bus frames/s {frames[0]:.0f} {frames[1]:.0f}; wire busy (47+8n bits x1.15 stuffing, 500 kbps) {busy[0]:.1%} {busy[1]:.1%}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0].endswith(".npz"):
        for path in args:
            print(path)
            report((Run.load(path).cadence(), None, None))
    else:
        report(measure(float(args[0]) if args else 10.0, int(args[1]) if len(args) > 1 else 3))
