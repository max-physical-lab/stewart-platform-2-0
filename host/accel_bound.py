"""The acceleration a real run is held to (X68), at the crank, deg/s²: ONE rule, for host.server's safety layer only (unify-plan P1.14a; legsd keeps no copy).

Class (a), protection of the transmission (docs/unify-plan/17-limits.md L5). Evidence, camera-judged (visualhome after every round;
the encoder sits upstream of the belt and cannot see a slip, so encoder-only runs are not evidence of no slip):
  clean  5,000 deg/s² — 3 rounds × 10 cosine z-pulses at V 150 deg/s, all legs ≤ 0.16° (2026-11-29, felix ~/tmp/sp2/zpulse*.jsonl);
  slips  6,000 (leg 0 36.2°, leg 1 2.6°), 6,500 (leg 3, every round), 9,500 (leg 0 17.65°), a ≥20k step (leg 0 29.5°, run-20261129-191913).
The threshold is stochastic (leg 0 slipped at 6k after surviving 9.5k): a friction clamp, not a fixed strength. The user set the cap at
5,000 (2026-11-29, "就5000"). Re-measured after the crank clamps of legs 0/3/1 are tightened; the motor's own bound is above all of it.
`within` admits up to the cap itself (5,000 ran clean); above it is refused, not smoothed.
"""

from __future__ import annotations

A_MOTOR_BOUND = 86650.0  # deg/s²: the motor's bound (doc 16 row 6: 0.8·amax/N)
A_CLEAN_OBS = 5000.0  # deg/s²: the largest camera-checked clean level
A_SLIP_OBS = 6000.0  # deg/s²: the lowest observed slip (stochastic)
A_LIM = min(A_MOTOR_BOUND, A_CLEAN_OBS)  # deg/s²: the user's cap (2026-11-29), at the clean level, under the lowest slip
A_LIM_NOTE = "transmission slips from 6,000 deg/s² (camera, 2026-11-29); clean at 5,000; user cap 5,000 (X68, L5)"


def within(acc: float) -> bool:
    """True when an acceleration (deg/s²) is at most the cap (a float tolerance of 1e-9 relative: a plan made exactly at the cap runs)."""
    return acc <= A_LIM * (1 + 1e-9)


# ---- the peak accelerations the admission checks use (P1.14b2: every rig's move, script and stream is certified here, through `within`) ----
MIN_JERK_PEAK = 10 / 3**0.5  # |u''| max over τ ∈ [0, 1] of the min-jerk profile u = 10τ³ − 15τ⁴ + 6τ⁵ (at τ = ½ ± 1/(2√3)): 60/(6√3)


def move_peak_accel(dq_max: float, T: float) -> float:
    """The peak acceleration (deg/s²) of a min-jerk move of `dq_max` deg over T s (host/plan.py's profile)."""
    return MIN_JERK_PEAK * dq_max / (T * T)


def cosine_peak_accel(far: float, dur: float, cycles: float) -> float:
    """The peak acceleration (deg/s²) of a cosine move θ = far/2·(1 − cos(2π·cycles·t/dur)): cycles ½ (an arrive), 1 (a roundtrip)."""
    return far / 2 * (2 * 3.141592653589793 * cycles / dur) ** 2


def sampled_peak_accel(traj, dt: float) -> tuple[float, int, int]:
    """The largest |Δ²θ|/dt² of a sampled trajectory (N x 6, deg), and where it is: (deg/s², sample index, leg)."""
    import numpy as np  # noqa: PLC0415 (this module stays importable without numpy until a sampled trajectory is checked)

    a = np.abs(np.diff(np.asarray(traj, float), 2, axis=0)) / (dt * dt)
    k, i = np.unravel_index(int(np.argmax(a)), a.shape)
    return float(a[k, i]), int(k) + 1, int(i)
