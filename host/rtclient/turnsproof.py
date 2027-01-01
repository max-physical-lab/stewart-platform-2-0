"""The rtcore machine's turns-proven state, the camera's whole-turn proof (host/rules/zeros.py): the flag, the count of its ends, the turns
writes in flight, and the one lock that orders them."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator

from hwc.serve.refused import Refused


class TurnsProof:
    def __init__(self) -> None:
        self.proven = False  # in memory only (a hub restart clears it)
        self.epoch = 0  # counts every end of the state: a proof taken across one is void
        self.writes = 0  # origin and set_calib in flight: no proof is set meanwhile
        self.lock = threading.Lock()  # an end and a proof's set are serialized

    def end(self) -> None:
        """Ends the turns-proven state and counts the end: a proof taken across one is void (host/rules/zeros.py). The count is read-modify-write:
        it runs under the lock, so two ends always count twice."""
        with self.lock:
            self.epoch += 1
            self.proven = False

    @contextlib.contextmanager
    def writing(self) -> Iterator[None]:
        """Brackets a command that changes the daemon's turns or the host's calibration (origin, set_calib).
        In flight no proof is set, and one taken across it is void, even if the command fails (host/rules/zeros.py)."""
        with self.lock:
            self.writes += 1
            self.epoch += 1
            self.proven = False
        try:
            yield
        finally:
            with self.lock:
                self.writes -= 1
                self.epoch += 1
                self.proven = False

    def prove(self, proven: bool, epoch: int) -> None:
        """Sets the proof unless an end counted since the check read `epoch`, or a turns write is in flight.
        Under the lock, so an end cannot land between the epoch test and the set (host/rules/zeros.py)."""
        with self.lock:
            if self.epoch == epoch and not self.writes:
                self.proven = proven

    @contextlib.contextmanager
    def held(self, epoch: int) -> Iterator[None]:
        """Holds the proof's lock over the block, so no end lands in it. Raises Refused when the proof admitted under `epoch` has ended."""
        with self.lock:
            if not (self.proven and self.epoch == epoch):
                raise Refused("the camera's whole-turn proof ended")
            yield
