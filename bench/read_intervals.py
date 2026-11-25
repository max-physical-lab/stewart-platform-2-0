"""Position-read intervals of a recorded run (ident.log Run .npz, e.g. bench.hang_hunt record): median / p99 / std / mean Hz per leg and pooled.

    uv run python -m bench.read_intervals <run.npz> [<run.npz> ...]

A new read = the drive's stamp jumped by more than 2 ms (the host-time stamp also drifts by < 0.1 ms with the clock fit); the first second after the stream starts is left out.
"""
from __future__ import annotations

import sys

import numpy as np

from ident.log import Run


def intervals_ms(run: Run, skip_s: float = 1.0) -> list[np.ndarray]:
    t0, out = run.tick_t[0] + skip_s, []
    for i in range(6):
        t = run.read_t[:, i]
        t = t[np.isfinite(t) & (t > t0)]
        new = np.r_[True, np.diff(t) > 2e-3]  # (a stamp moves by < 0.1 ms between ticks as the clock fit settles: not a new read)
        out.append(np.diff(t[new]) * 1e3)
    return out


def line(name: str, x: np.ndarray) -> str:
    alt = float(np.mean((x[1:] > 1.6 * x[:-1]) | (x[:-1] > 1.6 * x[1:]))) if len(x) > 2 else float("nan")
    return (f"{name}: n {len(x):5d}  median {np.median(x):5.2f}  p99 {np.percentile(x, 99):5.2f}  std {x.std():5.2f} ms  "
            f"mean {1e3 / x.mean():5.1f} Hz  alternating {alt:4.0%}")


if __name__ == "__main__":
    for path in sys.argv[1:]:
        d = intervals_ms(Run.load(path))
        print(path)
        for i, x in enumerate(d):
            print(" ", line(f"leg {i}", x))
        print(" ", line("all  ", np.concatenate(d)))
