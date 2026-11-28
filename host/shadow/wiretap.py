"""A read-only tap on the link's bytes (docs/unify-plan/05 P2.2): what LinkCore wrote and read, both directions, stamped on the
link clock, the same bytes and place as the raw log (host/linklog.py RawLog). A bounded ring: full, a record is counted and
dropped; it never blocks and never raises (it runs on the tick's write path and the reader's). The shadow's feed drains it.
Standard library only: the hub imports it (tests/test_real_no_sim_imports.py)."""

from __future__ import annotations

import threading
from collections import deque

DOWN, UP = 0, 1  # host → G474, G474 → host (host/linklog.py's directions)
CAP = 16384  # records: ~10 s at 1600 records/s (an 800 Hz TARGET down, its STATUS up)


class WireTap:
    def __init__(self, clock, cap: int = CAP):
        self.clock, self.cap = clock, cap
        self.q: deque[tuple[float, int, bytes]] = deque()
        self.lock = threading.Lock()
        self.dropped = self.taken = 0

    def add(self, direction: int, data: bytes | bytearray) -> None:
        try:
            t = self.clock.now()
            with self.lock:
                if len(self.q) >= self.cap:
                    self.dropped += 1
                    return
                self.q.append((t, direction, bytes(data)))
                self.taken += 1
        except Exception:  # noqa: BLE001 — a tap never takes the link down with it
            self.dropped += 1

    def down(self, data: bytes | bytearray) -> None:
        self.add(DOWN, data)

    def up(self, data: bytes | bytearray) -> None:
        self.add(UP, data)

    def drain(self, max_n: int | None = None) -> list[tuple[float, int, bytes]]:
        """The oldest records first (all, or the oldest max_n), removed from the ring."""
        with self.lock:
            n = len(self.q) if max_n is None else min(max_n, len(self.q))
            return [self.q.popleft() for _ in range(n)]

    def __len__(self) -> int:
        return len(self.q)
