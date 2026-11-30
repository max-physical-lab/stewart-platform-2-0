"""Vision Follow (user 11-30: "以後…用視覺及時地給予增量的修補"): the camera's streamed rows (host/visionstream.py) corrected into each leg's
zero as increments (host/caltrim.py), in whatever the machine is doing. A slipped or knocked leg is brought back to where the host thinks it
is while it moves; a missed correction is only one increment fewer (the next one goes on from where the leg is).

    rows      the stream's trusted rows (rms_px ≤ TRUST_PX, σ_row ≤ ROW_SIGMA_DEG) whose exposure came after the last increment by SETTLE:
              their e = true − read is measured against the zero error the host now drives to (host/readhist.py machine_feed: the host's
              `cal`), so a row exposed before an increment says what that increment already took
    estimate  after N such rows, per leg the median of e and its spread (1.4826 · MAD)
    apply     each leg whose |median| clears DEAD = 3 · max(spread, FLOOR) / √N: trim by −median (the leg moves by it: the host ramps its
              trim at host/level.py RAMP under whatever the mode sends); larger than MAX_STEP: not applied, said (no single row of
              the camera's is that sure of a whole turn's worth; Calibrate (host/visionzero.py) re-zeroes those)

The loop is deadbeat with its dead time waited out (each increment is the whole measured error, then fresh rows): it cannot ring.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque

import numpy as np

from host import caltrim

N = 6  # trusted rows per estimate (camd streams ~15 Hz: ~0.4 s)
SETTLE = 0.05  # s: a row's exposure this long after an increment is measured against it (the read feed polls every 4 ms)
FLOOR = 0.1  # deg: the spread no estimate is credited below (the camera's still noise is 0.15° a row)
MAX_STEP = 12.0  # deg: an estimate beyond it is not applied (MAX_ZERO's size: a slip that large is Calibrate's, not a nudge's)
EVENTS = 200  # increments kept for the page


class VisionTrim:
    def __init__(self, live, clock=time.monotonic):
        self.live, self.clock = live, clock
        self.on = False
        self.since = -math.inf  # the last increment's instant (monotonic): rows exposed before it + SETTLE wait
        self.events: deque[dict] = deque(maxlen=EVENTS)  # {at, legs, deg} applied; {at, legs, deg, why} not
        self.counts = {"rows": 0, "used": 0, "estimates": 0, "applied": 0}
        self._rows: list[np.ndarray] = []
        self._lock = threading.Lock()

    def set_on(self, on: bool) -> None:
        with self._lock:
            self.on, self._rows = bool(on), []
            self.since = self.clock()

    def consume(self, row: dict) -> None:
        """One stream row (host/visionstream.py, called on its thread in detection order)."""
        with self._lock:
            if not self.on:
                return
            self.counts["rows"] += 1
            t = row.get("t_exp")  # (a Measure's still has none: only the stream's rows are corrected from)
            if t is None or not (row.get("ok") and row.get("trusted")) or t < self.since + SETTLE:
                return
            self.counts["used"] += 1
            self._rows.append(np.asarray(row["e_deg"], float))
            if len(self._rows) < N:
                return
            e, self._rows = np.array(self._rows), []
        self._estimate(e)

    def _estimate(self, e: np.ndarray) -> None:
        self.counts["estimates"] += 1
        med = np.median(e, axis=0)
        spread = 1.4826 * np.median(np.abs(e - med), axis=0)
        dead = 3 * np.maximum(spread, FLOOR) / math.sqrt(len(e))
        legs = [i for i in range(len(med)) if abs(med[i]) > dead[i]]
        if not legs:
            return
        at = time.time()
        big = [i for i in legs if abs(med[i]) > MAX_STEP]
        if big:
            self.events.append({"at": at, "legs": big, "deg": [round(-float(med[i]), 3) for i in big],
                                "why": f"beyond {MAX_STEP:g}°: Calibrate re-zeroes these"})
        fix = [i for i in legs if i not in big]
        if not fix:
            return
        with self._lock:  # rows from now on are measured against these increments
            self.since = self.clock()
            self._rows = []
        for i in fix:
            caltrim.trim(self.live, i, -float(med[i]))
        self.counts["applied"] += 1
        self.events.append({"at": at, "legs": fix, "deg": [round(-float(med[i]), 3) for i in fix]})

    def snapshot(self) -> dict:
        return {"on": self.on, "counts": dict(self.counts), "events": list(self.events)[-20:], "n": N, "floor_deg": FLOOR,
                "max_step_deg": MAX_STEP}
