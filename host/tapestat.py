"""The one delay/error computation of a run: a leg-bench run's (host/legs/engine.py computes it at the end of every run; analyses
import this same function) and the shadow's windows (host/shadow/metrics.py: shadow crank vs real reading).
The read position lags the command: read(t) ~ cmd(t - D). D = mean over the six legs of each leg's best-fit shift
(least squares, 0..60 ms, 0.1 ms resolution). Error = read(t) - cmd(t - D) with that one D for all legs: what is left
once the delay is removed. A run slower than `min_peak` (MIN_PEAK) deg/s has no identifiable delay: {"slow": True}."""

import numpy as np

MIN_PEAK = 10.0  # deg/s
MAX_DELAY = 0.060  # s


def stat(t, cmd, read, *, min_peak: float = MIN_PEAK) -> dict:
    """t (s, N), cmd and read (deg, N x 6) -> {"slow", "n", "peak", "delay_ms", "delay_leg_ms", "rms", "rms_leg", "max", "bias"}
    (a slow run has only slow, n and, when it has enough ticks, peak)."""
    t, cmd, rd = np.asarray(t, float), np.asarray(cmd, float), np.asarray(read, float)
    if len(t) < 20:
        return {"slow": True, "n": int(len(t))}
    peak = float(np.abs(np.gradient(cmd, t, axis=0)).max())
    if peak < min_peak:
        return {"slow": True, "n": int(len(t)), "peak": peak}

    def mse(i, tau):
        return float(np.mean((rd[:, i] - np.interp(t - tau, t, cmd[:, i])) ** 2))

    best = []
    for i in range(6):
        coarse = np.arange(0.0, MAX_DELAY + 1e-9, 0.001)
        c = coarse[int(np.argmin([mse(i, x) for x in coarse]))]
        fine = np.arange(max(0.0, c - 0.001), min(MAX_DELAY, c + 0.001) + 1e-9, 0.0001)
        best.append(float(fine[int(np.argmin([mse(i, x) for x in fine]))]))
    D = float(np.mean(best))
    e = np.stack([rd[:, i] - np.interp(t - D, t, cmd[:, i]) for i in range(6)], 1)
    return {"slow": False, "n": int(len(t)), "peak": peak, "delay_ms": 1e3 * D, "delay_leg_ms": [1e3 * x for x in best],
            "rms": float(np.sqrt((e ** 2).mean())), "rms_leg": np.sqrt((e ** 2).mean(0)).tolist(),
            "max": float(np.abs(e).max()), "bias": float(e.mean())}
