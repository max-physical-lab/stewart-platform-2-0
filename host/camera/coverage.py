"""The camera evidence a recovery move stands on: which accepted frames cover the time since the move was admitted, and until when. A gap, a
refused frame past its deadline, a stamp out of order or a new session starts a new coverage epoch, and the move's whole-turn proof ends with
it (host/rules/zeros.py). host/camera/visioncal.py feeds it; host/cal/zerogate.py arm_home_recovery asks it."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from typing import Any

from host.calrun import zerocheck
from host.rules import zeros


def _errors(row: dict) -> list[float] | None:
    """Extract the six finite residuals from a trusted camera row."""
    try:
        errors = [float(x) for x in row["e_deg"]]
        if (
            row.get("ok") is True
            and row.get("trusted") is True
            and len(errors) == 6
            and all(math.isfinite(x) for x in errors)
        ):
            return errors
    except (KeyError, TypeError, ValueError):
        pass
    return None


class Coverage:
    """`session`: the session now served (a new one starts a new epoch). `alive`: whether frames can still arrive."""

    def __init__(self, session: Callable[[], Any], alive: Callable[[], bool]):
        self._live_session, self._alive = session, alive
        self._lock, self._epoch, self._after, self._session = (
            threading.Lock(),
            0,
            time.monotonic(),
            session(),
        )
        self._session_after = self._after
        self._at: float | None = None
        self._seen: float | None = None
        self._reason = "no accepted camera frame"
        self._max_age: float | None = None

    def stale_row(self, source: Any, row: dict) -> bool:
        """Whether a streamed row belongs to another session than the one served, or was exposed before it was served."""
        with self._lock:
            self._sync()
            return source is not None and (source is not self._session or float(row["t_exp"]) <= self._session_after)

    def stale_pose(self, source: Any, t_mono: float) -> bool:
        """Whether a judged still's pose may not seed the served session: no source, another session, or an exposure before it was served."""
        with self._lock:
            self._sync()
            return (
                source is None
                or source is not self._session
                or not math.isfinite(t_mono)
                or t_mono <= self._session_after
            )

    def _sync(self) -> None:
        """Under the coverage lock, invalidate observations from an earlier session."""
        current = self._live_session()
        if current is not self._session:
            self._session = current
            self._epoch += 1
            self._session_after = self._after = time.monotonic()
            self._at, self._seen, self._reason = None, None, "the session changed"

    def gap(self, reason: str = "camera stream gap or failure") -> None:
        """Invalidate evidence, including results still queued before this gap."""
        with self._lock:
            self._epoch += 1
            self._after = time.monotonic()
            self._at = None
            self._seen = None
            self._reason = reason
        self._lost_proof()

    def _lost_proof(self) -> None:
        s = self._live_session()
        if s is not None and zeros.recovering(s.host.mode):
            zeros.end_turns_proven(s.machine)

    def _timestamp(self, row: dict, source) -> float | None:
        if source is None:
            self.gap("camera row has no session identity")
            return None
        try:
            at = float(row["mono"])
            exposure = float(row["t_exp"])
        except (KeyError, TypeError, ValueError):
            self.gap("camera frame has no valid timestamp")
            return None
        with self._lock:
            self._sync()
            if source is not self._session or not math.isfinite(exposure) or exposure <= self._session_after:
                return None
            chronological = (
                math.isfinite(at) and self._after < at <= time.monotonic() and (self._seen is None or at > self._seen)
            )
            if chronological:
                self._seen = at
        if not chronological:
            self.gap("camera frame timestamp is out of order")
            return None
        return at

    def row(self, row: dict, source: Any = None) -> None:
        at = self._timestamp(row, source)
        if at is None:
            return
        errors = _errors(row)
        if errors is None:
            with self._lock:
                if self._seen == at:
                    self._reason = str(row.get("why") or "camera frame is untrusted or invalid")
            return
        if max(map(abs, errors)) >= zerocheck.row_limit(row):
            # One adverse observation ends the temporary proof immediately; K rows
            # are only needed to latch and persist a slip alarm.
            zeros.end_turns_proven(source.machine)
            self.gap("camera residual exceeds the whole-turn limit")
            return
        self._accept(at, source, row.get("t_exp", at))

    def _accept(self, at: float, source: Any, exposure: float) -> None:
        """Advance the coverage generation from one accepted observation."""
        with self._lock:
            self._sync()
            if source is not self._session or exposure <= self._session_after:
                return
            now, prior = time.monotonic(), self._at
            late = prior is not None and self._max_age is not None and now - prior > self._max_age
            if not late and at > self._after and (prior is None or at > prior):
                self._at = at
                self._reason = ""
                return
            self._epoch += 1
            self._after = now
            self._at = None
            self._reason = (
                "camera frame arrived after the coverage deadline" if late else "camera frame timestamp is out of order"
            )
        self._lost_proof()

    def epoch(self) -> int:
        with self._lock:
            self._sync()
            return self._epoch

    def evidence(self, epoch: int, max_age_s: float | None) -> str | None:
        """A recovery needs continuous judged camera evidence, not just a recent sighting."""
        with self._lock:
            self._sync()
            if max_age_s is None or not math.isfinite(max_age_s) or max_age_s <= 0:
                return "camera coverage deadline is not established"
            self._max_age = max_age_s
            if not self._alive():
                return "camera stream is not running"
            if epoch != self._epoch or self._at is None:
                return f"camera coverage was lost: {self._reason}"
            age = time.monotonic() - self._at
            if not 0 <= age <= max_age_s:
                reason = self._reason or "no newer accepted frame"
                return f"camera evidence is stale (age {age:.3f} s; {reason})"
            return None

    def deadline(self, epoch: int, max_age_s: float | None) -> float | None:
        """Expiry is anchored to the producer timestamp, never the time of a refresh."""
        if max_age_s is None or self.evidence(epoch, max_age_s) is not None:
            return None
        with self._lock:
            self._sync()
            if epoch != self._epoch or self._at is None:
                return None
            return self._at + max_age_s
