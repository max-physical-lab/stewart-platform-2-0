"""The identification multisine about home (host/rules/excite.py, docs/bringup.md §3) as a routine: ten lines 2–79 Hz in heave, roll and pitch,
faded in over 0.5 s and out over the last `taper` s before `secs`, so that it ends at rest on home. `scale` is its size: 1 is the full stream
(the largest the plan room admits), a smaller one is a dry run before it. A routine is immutable, so a smaller multisine is another routine,
not a multiplier on a run.

`secs` is at most T_MULTI, the end of the multisine: the squares that used to follow it were steps no crank limit admits (#1293)."""

from __future__ import annotations

import numpy as np
from hwc.serve.routines.schema import Param
from hwc.serve.routines.script import Script

from host.rules import excite as stream

# VERSION 2: the full stream is now the admissible size (#1293), so the same parameters make another path
NAME, VERSION = "excite", 2
DOC = "The identification multisine, 2–79 Hz in heave, roll and pitch, faded out at the end"
MIN_TAPER = 0.2  # s: it ends in a fade to home (a cut at full amplitude is a step the drives would take as one)
SCHEMA = (
    Param(
        "secs",
        "num",
        6.0,
        "s",
        1.0,
        stream.T_MULTI,
        "length (the multisine ends at T_MULTI: nothing is played past it)",
    ),
    Param(
        "taper", "num", stream.TAPER, "s", MIN_TAPER, stream.T_MULTI, "the fade to home at the end (at most the length)"
    ),
    Param(
        "scale",
        "num",
        1.0,
        "",
        0.01,
        1.0,
        "the multisine's size: 1 the full stream (the plan room's largest), below 1 a dry run",
    ),
)


def build(p: dict) -> Script:
    secs, taper, scale = p["secs"], p["taper"], p["scale"]
    if taper > secs:
        raise ValueError(
            f"excite taper {taper!r}: want {MIN_TAPER:g} ≤ taper ≤ secs {secs:g} (it ends faded out, at home)"
        )

    def trajectory(t: float) -> np.ndarray:
        return scale * stream.offset(t, secs, taper)

    return Script(
        f"excite, {secs:g} s, taper {taper:g} s" + ("" if scale == 1.0 else f", ×{scale:g}"), trajectory, secs
    )


def f_max(p: dict) -> float:
    return max(hz for hz, *_ in stream.SINES)
