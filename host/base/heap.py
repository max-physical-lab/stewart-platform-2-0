"""The process's long-lived heap out of the cycle collector, once (#344, #362, #398).

A full collection over the hub's long-lived objects (modules, numba's typing tables, the motion space's scene: ~166 k objects) took
30–42 ms on oscar and 190 ms on a loaded felix (#362: it killed a chirp); frozen (gc.freeze), 0.01–0.28 ms (#344). Freezing is for what
lives as long as the process. A session is not: its link, machine, keeper, runner and twin are a graph of cycles (~600 objects, 12-06:
counted under gc.DEBUG_SAVEALL) that only the collector frees. Frozen with the heap, a closed or failed session was never freed: every failed
open of a REAL hub with motor power off kept ~50 MB until felix ran out of memory (#398).

So the heap is frozen once, warm (`warm` imports and builds what every session shares: the plant's and the guard's modules, the motion
space's collider), and before any machine session is opened: what is frozen is the process's, and every session stays the
collector's. It runs at the hub's build (host/served/realbuild.py), before its first session, present or absent. It is the
server's policy (host/server.py `enable()`): a library user (tests, scripts) keeps the collector as it is, and settle() is a no-op there."""

from __future__ import annotations

import gc
import threading


class Heap:
    """A process's heap policy: off (a library user) until enabled; frozen at most once."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.enabled = False
        self.settled = False

    def settle(self, warm=None) -> bool:
        with self.lock:
            if self.settled or not self.enabled:
                return False
            if warm is not None:
                warm()
            gc.collect()
            gc.freeze()
            self.settled = True
            return True


PROCESS = Heap()  # this process's


def enable() -> None:
    """This process freezes its heap at its first settle() (the server's main, before it serves)."""
    PROCESS.enabled = True


def settle(warm=None) -> bool:
    """Once per process, with no session alive: `warm()` (what every session shares, built now), then the heap out of the collector.
    -> True when this call froze it (False: settled before, or not enabled in this process)."""
    return PROCESS.settle(warm)


def settled() -> bool:
    return PROCESS.settled
