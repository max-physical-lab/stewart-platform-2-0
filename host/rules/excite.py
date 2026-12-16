"""The excite stream (docs/bringup.md §3), a pose about home: a multisine 2–79 Hz for the linear gains and delay, then big
heave and roll squares at periods incommensurate with the reads' rhythm (each step is seen at a new phase), which drive the
drive to its speed and torque ceilings, then small squares that ring at the loop's own frequency (what puts kv in reach).
The host plays its multisine as the `excite` routine generator (host/routines/generators/excite.py); ident/servo.py fits the drives to what it recorded."""

from __future__ import annotations

from functools import cache

import numpy as np

from core.profile import smoothstep
from space.scene import home_pose

T_MULTI, T_BIG, T_END = 7.0, 14.0, 19.0  # s: the multisine ends, the big squares end, the small squares end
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
)  # Hz, heave mm, roll°, pitch°: past
# the reads' Nyquist (half their rate: 59.4 Hz measured on the board's default rotation, host/link/reads.py) the model sees what aliases
BIG = (8.0, 3.0, 0.307, 0.431)  # heave mm, roll deg, their periods s
SMALL = (0.5, 0.08, 0.263, 0.347)


@cache
def home() -> np.ndarray:
    """The built motion space's home pose (read once: the stream is sampled every tick)."""
    return home_pose()


def square(t: float, period: float) -> float:
    return 1.0 if (t // (period / 2)) % 2 == 0 else -1.0


def excite(t: float, scale: float = 1.0) -> np.ndarray:
    """The pose (mm, deg) streamed at s after the start; `scale` < 1 shrinks it about home (a dry run: it does not reach
    the ceilings, so only the delay and the gains are fitted from it)."""
    h = home()
    return h + scale * (_excite(t, h) - h)


def _excite(t: float, h: np.ndarray) -> np.ndarray:
    f = smoothstep(t / 0.5)
    if t < T_MULTI:
        d = sum(
            np.array([0, 0, z, r, p, 0.0]) * np.sin(2 * np.pi * hz * t + 0.9 * i)
            for i, (hz, z, r, p) in enumerate(SINES)
        )
        return h + f * d
    z, r, pz, pr = BIG if t < T_BIG else SMALL
    return h + np.array([0, 0, z * square(t, pz), r * square(t, pr), 0, 0])


def offset(t: float) -> np.ndarray:
    """The stream's pose about home (mm, deg) at `t` s: what `excite` adds to home at scale 1, free of the built motion space's home (the stream is
    home plus this; host/routines/generators/excite.py plays it as a routine, whose rows are offsets)."""
    return _excite(t, np.zeros(6))
