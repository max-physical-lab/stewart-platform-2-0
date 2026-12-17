"""The drive modes from a tap (docs/bringup.md §6): the ring-down of the six cranks after a hammer tap straight down on the
held plate.

The plate's modes are the servo springs on the cranks (docs/impulse-singularity.md): near home the vertical tap rings the
z/roll/pitch cluster, one frequency, f = √(kp·kv_eff)/2π with kv_eff = kv·J0/(J0 + Jr), decaying at σ = kv_eff/2 (the loop
s² + kv_eff·s + kp·kv_eff). So the tap measures what the host scripts and Balance cannot see (kv ×0.4..×2.5 and J0 ×1.3 move
none of their metrics): the drive's stiffness and damping against a hammer, which is what Return's strike meets.

`deviations` reads it from the encoders alone (no marker, no tap time, no tap size): per leg the deviation from its baseline (the
hold before the tap), from the first sample above the noise. The fit to these deviations is ident/tapfit.py (a waveform match
against the simulated machine).
"""

from __future__ import annotations

import numpy as np

from host.base.linkvocab import RATIO

from .suite import LEAD

BASE = (0.3, 0.8)  # s after the move home that the baseline is read over: the tap comes later than this
RING_S = 0.25  # s of ring-down fitted
LSB = (
    2 * np.pi / 16384 / RATIO
)  # rad of crank: one count of the 14-bit motor encoder through the gearbox ratio (the host's RATIO)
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
