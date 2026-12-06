"""The identification stream's multisine about home (host/rules/excite.py, docs/bringup.md §3): ten lines 2–79 Hz in heave, roll and pitch, faded in over
0.5 s and out over the last `taper` s so that it ends at rest on home. Its dry runs are the run's `amp` (0.25, then 0.4), not a parameter.

`secs` stops at the end of the multisine (T_MULTI): the big and small squares after it are steps, and a crank that must change by degrees within one
tick accelerates at 6.1e7 deg/s² at amp 0.25 (measured 12-07 through host/rules/scriptmath.py crank_motion), 12,000 times the cap a routine is held to
(host/safety/accel.py A_PLAN); a routine is never slowed, so the squares cannot be a routine."""

from __future__ import annotations

import numpy as np

from core.profile import smoothstep
from host.routines.schema import Param
from host.rules import excite as stream
from host.rules.scriptmath import Script

NAME, VERSION = "excite", 1
DOC = "The identification multisine, 2–79 Hz in heave, roll and pitch, faded out at the end"
MIN_TAPER = 0.2  # s: it ends in a fade to home (a cut at full amplitude is a step the drives would take as one)
SCHEMA = (
    Param("secs", "num", 6.0, "s", 1.0, stream.T_MULTI, "length (the multisine ends at 7 s: the squares after it are steps no crank limit admits)"),
    Param("taper", "num", 1.0, "s", MIN_TAPER, stream.T_MULTI, "the fade to home at the end (at most the length)"),
)


def build(p: dict) -> Script:
    secs, taper = p["secs"], p["taper"]
    if taper > secs:
        raise ValueError(f"excite taper {taper!r}: want {MIN_TAPER:g} ≤ taper ≤ secs {secs:g} (it ends faded out, at home)")

    def trajectory(t: float) -> np.ndarray:
        return (1.0 - smoothstep((t - (secs - taper)) / taper)) * stream.offset(t)

    return Script(f"excite, {secs:g} s, taper {taper:g} s", trajectory, secs)


def f_max(p: dict) -> float:
    return max(hz for hz, *_ in stream.SINES)
