"""Whether this Mac can give a ball test on the real machine the cores it needs, asked before each run (evals/balltests.py): a run waits while it cannot.

A run cannot be paused, a ball is rolling, so the pause is between two runs. What a busy Mac takes from a run is the camera's frames: on 12-27 another project's
tests brought felix's load to 610, and the tick (sp2-daemon) missed none while the camera daemon gave 93 frames a second of 120, with holes to 242 ms.
So the question is whether a core stands free for the next thread that wants one, not how much else runs (the load average: at 81-147 two runs lost no
frame, and it stays high for minutes after the work has ended), and whether the heat has clocked the cores down. In the 625 s of the camera's log that day (its
`ball_second` lines) beside jobdesk's samples of the same 5 s:

    a core or more idle, heat under 2       423 s, none with a hole of 50 ms or more
    otherwise                               202 s, 33 with one

Work that starts during a run is not foreseen. host/base/balljudge.py then says so: a failure where the camera left frames out is void, and is run again."""

from __future__ import annotations

import os
import time
from collections.abc import Callable

import psutil

from core import cpuuse

FREE = 1.5  # cores idle before a run: the one that has to be free in it, and what a run itself takes (0.4: felix idles 5.2 without, 4.8 in one)
HOT = 2  # macOS's thermal pressure from which a fanless Mac clocks its cores down (core/cpuuse.py)
OVER_S = 5.0  # s the idle cores are averaged over


def short() -> str | None:
    """What this Mac lacks for a run, by the OVER_S from now (None: nothing)."""
    idle = (os.cpu_count() or 1) * (1 - psutil.cpu_percent(OVER_S) / 100)
    heat = cpuuse.thermal()()
    if heat is not None and heat >= HOT:
        return f"it is hot (thermal pressure {heat}, a run needs under {HOT})"
    return None if idle >= FREE else f"{idle:.1f} cores are idle, a run needs {FREE:g}"


def wait(say: Callable[[str], None]) -> None:
    """Return once this Mac can carry a run. What it waits for is said when the wait begins, and how long it took when it ends."""
    since, why = time.monotonic(), short()
    if why is None:
        return
    say(f"  waiting: this Mac is busy: {why}")
    while short() is not None:
        pass  # (`short` itself takes OVER_S)
    say(f"  going on after {time.monotonic() - since:.0f} s")
