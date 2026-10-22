"""Fit a drive to a real tap by matching the ring-down's waveform against the simulated machine's own (docs/bringup.md §3, §6).

The vertical tap rings several modes of the plate on the cranks at once (z, roll, pitch near 50 Hz and others, in shares that
change with the drive), so no (f, σ) of "the" ring is a smooth function of the drive: a single damped sinusoid or two jump
between modes across the grid of drives (±3–4 % scatter, from the single-sinusoid fit since retired). The simulated machine rings the same modes
the real one does, so its trace is the model: `residuals` is the six legs' reads of a real tap less the plant's crank
trace of the same hammer (sim.tap_trace) at the reads' times, each leg its own amplitude (the tap's size and exact point are not
known), one time shift (the read's latency, the onset's 10 ms quantisation). Smooth in the drive, so least squares works.
"""

from __future__ import annotations

import numpy as np

from .tap import RING_S, deviations

PRE = 0.01  # s of the baseline kept before the onset
SHIFTS = np.arange(-0.03, 0.03, 0.0005)  # s: the time shifts `mismatch` tries


def window(run) -> tuple[float, list]:
    """(onset, per leg (t − onset, deviation)) of a real tap Run, onset−PRE .. onset+RING_S."""
    onset, legs = deviations(run)
    out = []
    for t, d in legs:
        w = (t >= onset - PRE) & (t < onset + RING_S)
        out.append((t[w] - onset, d[w]))
    return float(onset), out


def residuals(data: list, trace: tuple, shift: float, scale: float) -> np.ndarray:
    """Reads `data` (window()) less the model `trace` (t, (n, 6)) shifted by `shift` s, each leg its own amplitude;
    divided by `scale` (the reads' rms)."""
    tm, q = trace
    out = []
    for i, (t, d) in enumerate(data):
        m = np.interp(t - shift, tm, q[:, i])
        a = (m @ d) / max(m @ m, 1e-30)
        out.append((d - a * m) / scale)
    return np.concatenate(out)


def profiled(data: list, trace: tuple, scale: float, shifts=SHIFTS) -> tuple[np.ndarray, float]:
    """(`residuals` at the best shift, that shift s): the shift is a nuisance, so it is solved out (a scan, then a parabola
    through the best three) and the drive's residual stays smooth in the drive."""
    cost = [float(np.sum(residuals(data, trace, s, scale) ** 2)) for s in shifts]
    k = min(max(int(np.argmin(cost)), 1), len(shifts) - 2)
    a, b, c = cost[k - 1], cost[k], cost[k + 1]
    den = a - 2 * b + c
    best = float(shifts[k] + (0.5 * (a - c) / den if den > 1e-12 else 0.0) * (shifts[1] - shifts[0]))
    return residuals(data, trace, best, scale), best


def mismatch(data: list, trace: tuple, shifts=SHIFTS) -> tuple[float, float]:
    """(residual rms / signal rms, the best shift s) of a real tap against a model trace."""
    scale = float(np.sqrt(np.mean(np.concatenate([d for _, d in data]) ** 2)))
    r, best = profiled(data, trace, scale, shifts)
    return float(np.sqrt(np.mean(r ** 2))), best
