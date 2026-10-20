"""The drive modes from a tap (docs/bringup.md §6): the ring-down of the six cranks after a hammer tap straight down on the
held plate.

The plate's modes are the servo springs on the cranks (docs/impulse-singularity.md): near home the vertical tap rings the
z/roll/pitch cluster, one frequency, f = √(kp·kv_eff)/2π with kv_eff = kv·J0/(J0 + Jr), decaying at σ = kv_eff/2 (the loop
s² + kv_eff·s + kp·kv_eff). So the tap measures what the host scripts and Balance cannot see (kv ×0.4..×2.5 and J0 ×1.3 move
none of their metrics): the drive's stiffness and damping against a hammer, which is what Return's strike meets.

`ring` reads it from the encoders alone (no marker, no tap time, no tap size): per leg the deviation from its baseline (the
hold before the tap), from the first sample above the noise; one (f, σ, φ) shared by the six legs, each leg its own signed
amplitude (variable projection), over RING_S s. The reads are 100 Hz per leg on six clocks, so the six legs together sample the
~55 Hz mode at ~600/s and the aliasing of any one leg does not matter.
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import minimize

from .suite import LEAD

BASE = (0.3, 0.8)  # s after the move home that the baseline is read over: the tap comes later than this
RING_S = 0.25  # s of ring-down fitted
LSB = 2 * np.pi / 16384 / 16  # rad of crank: one count of the 14-bit motor encoder through N = 16
SIGMAS = 6.0  # the onset is the first read this many noise sd (at least one count) off its baseline


def deviations(run) -> tuple[np.ndarray, list]:
    """(onset time, per leg (t, q − baseline)) of a tap Run."""
    t0 = run.tick_t[0] + LEAD
    legs, onset = [], np.inf
    for i in range(run.sent.shape[1]):
        t, q = run.reads(i)
        b = (t >= t0 + BASE[0]) & (t < t0 + BASE[1])
        base, noise = np.median(q[b]), max(np.std(q[b]), LSB)
        d = q - base
        hit = np.where((t > t0 + BASE[1]) & (np.abs(d) > SIGMAS * noise))[0]
        if len(hit):
            onset = min(onset, t[hit[0]])
        legs.append((t, d))
    return np.array(onset), legs


def _fit_one(f, s, phi, t, ys):
    """Residual sum of squares at (f, σ, φ): every leg moves as a_i·e^{−σt}·cos(2πft + φ) (a mode of the cranks is real: one
    waveform, a signed amplitude a_i a leg; the common phase is what tells f from its alias, the reads being ~100 Hz a leg)."""
    rss = 0.0
    for tt, y in zip(t, ys):
        b = np.exp(-s * tt) * np.cos(2 * np.pi * f * tt + phi)
        rss += float(y @ y - (y @ b) ** 2 / (b @ b))
    return rss


def ring(run) -> dict:
    """{f_hz, sigma (1/s), rms (rad of crank, the residual), misfit (rms over the signal's), onset (s into the run)}; nan if no tap was seen."""
    onset, legs = deviations(run)
    if not np.isfinite(onset):
        return {k: float("nan") for k in ("f_hz", "sigma", "rms", "onset", "misfit")}
    t, ys = [], []
    for tt, d in legs:
        w = (tt >= onset - 0.002) & (tt < onset + RING_S)
        t.append(tt[w] - onset)
        ys.append(d[w])
    grid = [(f, s, p) for f in np.arange(30.0, 80.0, 0.5) for s in (20.0, 40.0, 80.0, 160.0, 320.0) for p in np.arange(0, np.pi, np.pi / 8)]
    f0, s0, p0 = min(grid, key=lambda g: _fit_one(*g, t, ys))
    sol = minimize(lambda x: _fit_one(x[0], x[1], x[2], t, ys), [f0, s0, p0], method="Nelder-Mead",
                   options={"xatol": 0.01, "fatol": 1e-20, "maxiter": 600,
                            "initial_simplex": [[f0, s0, p0], [f0 + 0.5, s0, p0], [f0, s0 * 1.15, p0], [f0, s0, p0 + 0.2]]})
    n = sum(len(y) for y in ys)
    sig = float(np.sqrt(sum(float(y @ y) for y in ys) / n))
    return {"f_hz": float(sol.x[0]), "sigma": float(sol.x[1]), "rms": float(np.sqrt(sol.fun / n)), "onset": float(onset - run.tick_t[0]),
            "misfit": float(np.sqrt(sol.fun / n) / sig)}  # residual over signal: a tap off the centre rings two modes, one waveform fits badly
