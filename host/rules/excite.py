"""The identification stream (docs/bringup.md §3): a multisine 2–79 Hz in heave, roll and pitch about home, faded in over 0.5 s and out over
the last TAPER s before T_MULTI, so that it ends at rest on home. The host plays it as the `excite` routine generator
(host/routines/generators/excite.py); ident/servo.py fits the drives to what it recorded.

Scale 1 is the full stream: SINES times FULL, the largest size the host's plan room admits (host/safety/accel.py A_PLAN; held by
tests/test_excite_admission.py). A smaller scale is a dry run. The big and small squares that used to
follow the multisine are gone (#1293): each step is an acceleration no crank limit admits, and the inertia they identified is a constant now."""

from __future__ import annotations

from functools import cache

import numpy as np

from core.profile import smoothstep
from space.scene import home_pose

T_MULTI = 7.0  # s: the multisine's length; the stream is at rest on home from here on
TAPER = 1.0  # s: the fade out before T_MULTI (a cut at full amplitude is a step the drives would take as one)
FULL = 0.28  # the full stream's size, a multiple of SINES: the largest 0.01 step whose peak crank acceleration is within A_PLAN
SINES = (
    (2.0, 3.0, 0.0, 0.0),
    (4.6, 0.0, 1.5, 0.0),
    (7.3, 0.0, 0.0, 1.2),
    (11.0, 0.0, 0.0, 0.8),
    (17.0, 0.4, 0.0, 0.0),
    (23.0, 0.0, 0.25, 0.0),
    (31.0, 0.0, 0.0, 0.2),
    (43.0, 0.1, 0.0, 0.0),
    (61.0, 0.0, 0.03, 0.0),
    (79.0, 0.0, 0.0, 0.02),
)  # Hz, heave mm, roll°, pitch° (the stream is FULL times these): past
# the reads' Nyquist (half their rate: 59.4 Hz measured on the board's default rotation, host/link/reads.py) the model sees what aliases


@cache
def home() -> np.ndarray:
    """The built motion space's home pose (read once: the stream is sampled every tick)."""
    return home_pose()


def square(t: float, period: float) -> float:
    return 1.0 if (t // (period / 2)) % 2 == 0 else -1.0


def excite(t: float, scale: float = 1.0) -> np.ndarray:
    """The pose (mm, deg) streamed at t s after the start: home plus `scale` times `offset`. `scale` < 1 is a dry run (it does not reach
    the plan room's limit, so only the delay and the gains are fitted from it)."""
    return home() + scale * offset(t)


def offset(t: float, secs: float = T_MULTI, taper: float = TAPER) -> np.ndarray:
    """The full stream's pose about home (mm, deg) at t s: the multisine, faded in over 0.5 s and out over the last `taper` s before `secs`,
    zero from `secs` on. host/routines/generators/excite.py plays it as a routine, with its own `secs` and `taper`."""
    if t >= secs:
        return np.zeros(6)
    return (1.0 - smoothstep((t - (secs - taper)) / taper)) * _multisine(t)


def _multisine(t: float) -> np.ndarray:
    d = sum(
        np.array([0, 0, z, r, p, 0.0]) * np.sin(2 * np.pi * hz * t + 0.9 * i) for i, (hz, z, r, p) in enumerate(SINES)
    )
    return FULL * smoothstep(t / 0.5) * d
