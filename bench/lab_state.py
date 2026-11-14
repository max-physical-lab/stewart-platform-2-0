"""Admission and cancellation of operations on the single shared bench device."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Ticket:
    kind: str
    cancelled: threading.Event = field(default_factory=threading.Event)


class LabState:
    """Only one operation may own the device; Stop invalidates it before waiting for I/O."""

    def __init__(self):
        self._lock = threading.Lock()
        self._ticket: Ticket | None = None
        self._state = "idle"
        self._reason = ""
        self._reason_state = "fault"
        self._stops = 0

    def begin(self, kind: str) -> Ticket | None:
        with self._lock:
            if kind == "reconnect" and self._state in ("fault", "offline") and not self._ticket and not self._stops:
                self._reason, self._state = "", "idle"
            if self._state != "idle":
                return None
            ticket = Ticket(kind)
            self._ticket = ticket
            self._state = "preparing" if kind == "experiment" else "running"
            return ticket

    def running(self, ticket: Ticket) -> bool:
        with self._lock:
            if self._ticket is not ticket or ticket.cancelled.is_set():
                return False
            self._state = "running"
            return True

    def dispatch(self, ticket: Ticket, fn):
        """Order a short serial submission atomically against accepting Stop."""
        with self._lock:
            if self._ticket is not ticket or ticket.cancelled.is_set() or self._state not in ("preparing", "running"):
                return None
            return fn()

    def stop(self) -> None:
        with self._lock:
            if self._ticket is not None:
                self._ticket.cancelled.set()
            self._stops += 1
            self._state = "stopping"

    def stopped(self) -> None:
        with self._lock:
            # An in-flight owner must finish before new operations are admitted.
            self._stops = max(0, self._stops - 1)
            if self._ticket is None and not self._stops:
                self._state = self._reason_state if self._reason else "idle"

    def finish(self, ticket: Ticket, error: str = "", offline: bool = False) -> None:
        with self._lock:
            if self._ticket is not ticket:
                return
            self._ticket = None
            if error and not self._reason:
                self._reason_state = "offline" if offline else "fault"
            self._reason = error or self._reason
            self._state = self._reason_state if self._reason else "stopping" if self._stops else "idle"

    def clear_fault(self) -> bool:
        with self._lock:
            if self._state != "fault" or self._ticket is not None or self._stops:
                return False
            self._state, self._reason = "idle", ""
            return True

    def fault(self, reason: str) -> None:
        self._failed(reason, "fault")

    def offline(self, reason: str) -> None:
        self._failed(reason, "offline")

    def _failed(self, reason: str, state: str) -> None:
        with self._lock:
            if self._ticket is not None and self._ticket.kind == "reconnect":
                return  # reconnect owns replacing the old, already-failed transport
            if self._ticket is not None:
                self._ticket.cancelled.set()
            self._reason, self._state, self._reason_state = reason, state, state

    def snapshot(self) -> dict:
        with self._lock:
            return {"state": self._state, "operation": self._ticket.kind if self._ticket else None,
                    "reason": self._reason}
