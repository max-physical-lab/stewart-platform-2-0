"""Vision Follow (user 11-30: "以後…用視覺及時地給予增量的修補"): the camera's streamed rows (host/camera/visionstream.py) corrected into each leg's
zero as increments (host/calrun/caltrim.py), in whatever the machine is doing. A slipped or knocked leg is brought back to where the host thinks it
is while it moves; a missed correction is only one increment fewer (the next one goes on from where the leg is).

Computes what the judge does not: a per-leg median and MAD spread over trusted rows, and the zero trim it earns (the judge gives one still's errors).

    rows      the stream's trusted rows (rms_px ≤ TRUST_PX, σ_row ≤ ROW_SIGMA_DEG) whose exposure came after the last increment by SETTLE:
              their e = true − read is measured against the zero error the host now drives to (host/link/readhist.py machine_feed: the host's
              `cal`), so a row exposed before an increment says what that increment already took
    estimate  after N such rows, per leg the median of e and its spread (1.4826 · MAD)
    apply     each leg whose |median| clears DEAD = 3 · max(spread, FLOOR) / √N: trim by −median (the leg moves by it: the host ramps its
              trim at host/rules/level.py RAMP under whatever the mode sends). No size limit of its own: the bound is the rows' (trusted, and
              agreeing within the deadband); beyond MAX_ZERO the file holds it in trim_pending (host/calrun/caltrim.py) until a Calibrate
              (host/camera/visionzero.py) folds it into whole turns

The loop is deadbeat with its dead time waited out (each increment is the whole measured error, then fresh rows): it cannot ring.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque

import numpy as np

from host.calrun import caltrim
from host.cal.calstore import origin_of

N = 6  # trusted rows per estimate (camd streams ~15 Hz: ~0.4 s)
SETTLE = (
    0.05  # s: a row's exposure this long after an increment is measured against it (the read feed polls every 4 ms)
)
FLOOR = 0.1  # deg: the spread no estimate is credited below (the camera's still noise is 0.15° a row)
EVENTS = 200  # increments kept for the page


class VisionTrim:
    """Follow: each batch of N trusted rows is one estimate, and its legs' zeros move by it (caltrim.trim, checked against the batch's Stop
    epoch). DECISION (round 7): a Stop voids the batch (the check), and the freeze holds the machine. A Follow turned OFF by a page (not a
    Stop) can still land the one estimate its batch already decided: it is a correction the page asked to stop only after it was made,
    bounded by one batch, and it moves nothing a Stop would hold. Stopping it sooner would need the check under VisionTrim's lock, which
    the runner's lock order does not allow (the increment runs under the runner's lock)."""

    def __init__(self, live, clock=time.monotonic):
        self.live, self.clock = live, clock
        self.on = False
        self.since = -math.inf  # the last increment's instant (monotonic): rows exposed before it + SETTLE wait
        self.events: deque[dict] = deque(maxlen=EVENTS)  # {at, legs, deg}: the increments applied
        self.counts = {"rows": 0, "used": 0, "estimates": 0, "applied": 0, "voided": 0}
        self.issuer: tuple = (None, None)  # (who, client) of the page that turned the follow on (set_on)
        self._rows: list[np.ndarray] = []
        self._source = None  # every row in a batch belongs to this exact session
        self._batch_epoch = 0  # the Stop count when the batch's first row was accepted (consume)
        self._lock = threading.Lock()

    def set_on(self, on: bool, who: str | None = None, client: str | None = None) -> None:
        """`who`/`client`: the page that turned the follow on (the lease holder's name, its page): every increment records it."""
        with self._lock:
            self.on, self._rows = bool(on), []
            self._source = None
            self.since = self.clock()
            self.issuer = (who, client)

    def origin(self) -> dict:
        who, client = self.issuer
        return origin_of("vision", verb="calrun.vision.follow", who=who, client=client)

    def consume(self, row: dict, *, source=None) -> None:
        """One stream row (host/camera/visionstream.py, called on its thread in detection order)."""
        with self._lock:
            if not self.on or source is None or self.live.session is not source:
                return
            if self._source is not source:
                self._rows = []
                self._source = source
            self.counts["rows"] += 1
            t = row.get("t_exp")  # (a Measure's still has none: only the stream's rows are corrected from)
            if t is None or not (row.get("ok") and row.get("trusted")) or t < self.since + SETTLE:
                return
            self.counts["used"] += 1
            if (
                not self._rows
            ):  # the batch's epoch: the Stop count when its first row was accepted (a Stop since voids the whole batch)
                self._batch_epoch = self.live.admitted_epoch()
            self._rows.append(np.asarray(row["e_deg"], float))
            if len(self._rows) < N:
                return
            e, self._rows = np.array(self._rows), []
            epoch = self._batch_epoch
        self._estimate(e, epoch, source)

    def _estimate(self, e: np.ndarray, epoch: int, source) -> None:
        self.counts["estimates"] += 1
        med = np.median(e, axis=0)
        spread = 1.4826 * np.median(np.abs(e - med), axis=0)
        dead = 3 * np.maximum(spread, FLOOR) / math.sqrt(len(e))
        legs = [i for i in range(len(med)) if abs(med[i]) > dead[i]]
        if not legs:
            return
        at, fix = time.time(), legs
        with self._lock:  # rows from now on are measured against these increments
            if not self.on:  # (a Stop turned Follow off: its estimate is dropped)
                return
            self.since = self.clock()
            self._rows = []
        done: list[int] = []
        for i in fix:
            try:
                caltrim.trim(self.live, i, -float(med[i]), origin=self.origin(), epoch=epoch, source=source)
            except ValueError:  # a Stop since this batch's first row voided the rest (check_stop): counted and never raised; the legs already
                # applied stay in the ledger (they moved the zeros), and only the legs not applied are voided (round 9 nit 6)
                self.counts["voided"] += len(fix) - len(done)
                break
            done.append(i)
        if done:
            self.counts["applied"] += 1
            self.events.append({"at": at, "legs": done, "deg": [round(-float(med[i]), 3) for i in done]})

    def snapshot(self) -> dict:
        return {
            "on": self.on,
            "counts": dict(self.counts),
            "events": list(self.events)[-20:],
            "n": N,
            "floor_deg": FLOOR,
        }
