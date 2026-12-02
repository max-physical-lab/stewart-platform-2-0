"""A lock-order recorder for the Stop tests (round 17 #204): wraps named locks, and records every edge (held, taken) seen on any thread.
`edges` is the set of such pairs; a test asserts the order it means (the admission lock S is never held over any lock but V)."""

from __future__ import annotations

import threading
from typing import Any


class Recorder:
    def __init__(self) -> None:
        self.edges: set[tuple[str, str]] = set()
        self._mu = threading.Lock()
        self._local = threading.local()

    def _stack(self) -> list[str]:
        if not hasattr(self._local, "held"):
            self._local.held = []
        return self._local.held

    def wrap(self, name: str, lock: Any) -> "Recorded":
        return Recorded(self, name, lock)

    def _taking(self, name: str) -> None:
        with self._mu:
            for held in self._stack():
                if held != name:
                    self.edges.add((held, name))

    def violations(self, forbidden_under: str, allowed: set[str]) -> set[tuple[str, str]]:
        """Edges that take a lock under `forbidden_under` other than one in `allowed` (the order the Stop tests pin)."""
        return {(a, b) for a, b in self.edges if a == forbidden_under and b not in allowed}


class Recorded:
    def __init__(self, rec: Recorder, name: str, lock: Any) -> None:
        self._rec, self._name, self._lock = rec, name, lock

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        self._rec._taking(self._name)
        ok = self._lock.acquire(blocking, timeout)
        if ok:
            self._rec._stack().append(self._name)
        return ok

    def release(self) -> None:
        held = self._rec._stack()
        held.reverse()
        held.remove(self._name)
        held.reverse()
        self._lock.release()

    def __enter__(self) -> "Recorded":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
