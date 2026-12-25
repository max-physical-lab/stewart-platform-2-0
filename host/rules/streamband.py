"""The stream filter's bandwidth ωn (rad/s, host/rules/setpoint.py StreamFilter): its default and the range a client may set (#390). Light:
the verb row (host/contract/verbtable.py) and the page's slider read it without loading the filter's kernel.

The kernel steps the critically damped spring by semi-implicit Euler (host/rules/setpoint_kernel.py step: v first, x from the new v). At
h = ωn·dt its step matrix has trace 2 − 2h − h² and determinant 1 − 2h: both eigenvalues are real and in [0, 1) while h ≤ H_MAX = 0.5 (it
settles as the continuous filter does); past 0.5 one is negative (the step flips sign every tick: it rings at half the tick rate, which the
continuous filter never does) and past 2√2 − 2 ≈ 0.83 that one is below −1 (it diverges). So:
  - a step is at most H_MAX/ωn s (StreamFilter.at integrates a longer tick in as many substeps: one at 800 Hz up to ωn 400);
  - ωn is at most H_MAX·HOST_HZ = 400 rad/s: past that every 800 Hz tick would be clamped and the filter would run slower than its clock.
The floor, 1 rad/s, is not numerical: it refuses 0 (a filter that never moves); a ramp's lag is 2/ωn (2 s at 1).
"""

from __future__ import annotations

import math

from host.base.rate import HOST_HZ

# rad/s: the default, chosen on the page's targets as the filter plays them back (host/rules/playout.py: a staircase drag ~60 Hz and the
# slider ~30 Hz, jittered; the drives' loop is 250-330 rad/s, ζ 0.3: not binding). Offline (design/motion/2026-12-05-stream/kinks.jsonl, the
# built rig's filter, crank cap and IK; medians of 5 seeds, smooth hand): at 80 a drag lags 47.5 ms and ripples 174 deg/s², the slider
# 63.8 ms and 110, where the filter before #390 (each target a step) at 50 lagged 52.5 / 60 ms and rippled 254 / 419: about the same lag
# (5 ms less on a drag, 4 more on the slider) with 68 % / 26 % of the ripple. Played back, 50 ripples 0.45 times as much as 80 for 15 ms
# more lag; 120 lags 40 / 55 ms and ripples 311 / 203. 80 is a point of that grid, between the drag's and the slider's equal-lag points
# (~70 and ~95, interpolated, not measured). The ripple still grows as ωn² (#390): the page's knob trades the two
OMEGA = 80.0
H_MAX = 0.5  # ωn·dt: the most a step may span and still settle without ringing (module docstring)
OMEGA_MIN = 1.0  # rad/s: refuses 0 (module docstring; mine, not numerical)
OMEGA_MAX = H_MAX * HOST_HZ  # rad/s: 400


def check(omega) -> float:
    """omega as a float within [OMEGA_MIN, OMEGA_MAX] (rad/s); ValueError otherwise (the verb row's bound, checked again where it is used)."""
    if isinstance(omega, bool) or not isinstance(
        omega, (int, float)
    ):  # (a bool or a string is no bandwidth, as the verb row's num says)
        raise ValueError(f"stream: omega is a number (rad/s), not {omega!r}")
    w = float(omega)
    if not (math.isfinite(w) and OMEGA_MIN <= w <= OMEGA_MAX):
        raise ValueError(f"stream: omega {w:g} rad/s is outside {OMEGA_MIN:g}..{OMEGA_MAX:g}")
    return w
