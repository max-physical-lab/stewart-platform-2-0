"""Whole-turn relabels seen in the G474's reads (host/link/linkcore.py counts them as `jumps`; host/safety/lastpose.py stops following).

A leg whose read steps half a turn or more from its own last known read was relabelled (a CONFIG, an ORIGIN, a G474 reset) when the crank
cannot have moved that far: judged per leg, against the reads' own G474 stamps, at the drive's fastest (V_MAX, the F5 field's 3000 RPM
over the ratio 16: 1125 deg/s, half a turn in 10 ms). Between two STATUS 1.25 ms apart that is any step of half a turn; across a stretch
the host did not see (lost STATUS, or STATUS with another leg unknown, which the bench's 2026-12-04 IMU campaign had: a move of 16 deg
judged across it froze the reference for the session, #334) a step the crank could have made is motion. A leg that was unknown in
between, or whose stamp went back (a reset), is judged by the step alone: the firmware re-origins a silent drive's leg to the whole turn
nearest its angle before (fw_q_forget), so only a CONFIG window can step it that far.

That window can land after the first read, not only before it (#599: a switched G474 boots in FW_UP_READY of silence, then the host's CONFIG or the
firmware's origin re-labels a leg one STATUS after its first angle, 22.5 deg in 47 ms, a step the crank could make). So a leg is `unsettled` for
SETTLE after its first read, after a gap, and after a stamp that went back: in it a half-turn step is a relabel whatever the time, as the first
read's is.

With the drives on nothing is excused: a half-turn step is a relabel however long the gap (#934: a gap that long can hide a turn the drive has
started turning back, and no drive takes a crank half a turn between two reads: a driven leg is read at most 30 ms apart (firmware FW_READ_MAX),
and the largest motion across one on the bench was 3.1 deg, 368k reads of 12-13). The bound above is for a crank something else moves. A turn
the drive has turned back below half before the next read leaves no step: no rule on the reads can see it.

That holds for reads the host saw in a row. When STATUS frames were lost between two reads (`lost`: the seq skipped, or the host flushed its input),
the G474 read the leg every 30 ms inside the stretch the host did not see, and the step is motion over that stretch: judged at the drive's
fastest like a crank something else moves (#1109: 72 % of the STATUS frames were lost for 40 s, a planned 98 deg/s move stepped 11.3 deg between
two received reads and read as a relabel, and the guard stopped the machine on it)."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from hw.servo import F5_RPM_MAX

from .calmodel import TURN
from host.base.linkvocab import RATIO

SETTLE = 1.0  # s of G474 stamp: fw_turn.c PRE_KEEP, the time a leg that answered again needs to be "well again" (its q_pre is let go then)
V_MAX = (
    F5_RPM_MAX * 2 * math.pi / 60 / RATIO
)  # rad/s: the crank's fastest (the F5 speed field's range, through the gearbox)


class TurnJumps:
    """Per leg: its last known (q, G474 stamp), whether a read came with its angle unknown since, and the stamp its unsettled stretch ends at."""

    def __init__(self, n: int) -> None:
        self.last: list[tuple[float, float] | None] = [None] * n
        self.gap = [False] * n
        self.until = [-math.inf] * n

    def judge(
        self,
        qok: int,
        q: Sequence[float] | NDArray[np.float64],
        t: Sequence[float] | NDArray[np.float64],
        driven: bool = False,
        lost: bool = False,
    ) -> list[tuple[int, float]]:
        """One STATUS: the legs it relabelled, each with its read before (rad). `driven`: the drives are on. `lost`: STATUS frames went missing
        between this one and the one before it (the step spans reads the host never saw)."""
        out: list[tuple[int, float]] = []
        for i, prev in enumerate(self.last):
            if not (qok >> i & 1 and math.isfinite(q[i]) and math.isfinite(t[i])):
                self.gap[i] = prev is not None
                continue
            ti = float(t[i])
            fresh = (
                prev is None or self.gap[i] or ti < prev[1]
            )  # a repeated stamp is no going back: the G474's 800 Hz STATUS repeats one (#943)
            if prev is not None:
                step, dt = abs(float(q[i]) - prev[0]), ti - prev[1]
                if step >= TURN / 2 and ((driven and not lost) or fresh or ti < self.until[i] or step > V_MAX * dt):
                    out.append((i, prev[0]))
            if fresh:
                self.until[i] = ti + SETTLE
            self.last[i], self.gap[i] = (float(q[i]), ti), False
        return out
