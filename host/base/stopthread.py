"""Joining a background thread from its stop(): the stop flag is set first, then this waits (bounded), then the caller closes what the thread uses.

A join with no bound could hang the server's shutdown on a thread stuck in a call, so the wait is STOP_S and a thread still running after it is
said on stderr (the caller then decides what it may close). A thread that stops itself, or never started, has nothing to wait for.
"""

from __future__ import annotations

import logging
from hwc.ops import jsonlog
import threading

STOP_S = 5.0  # s: a stop waits this long for its thread: a camd call waits its poll plus up to 2 s (camdfeed), a cold judge build takes seconds


def join(thread: threading.Thread, name: str) -> bool:
    """True when the thread has ended (or is the caller, or never ran); False, said on stderr, when it still runs after STOP_S."""
    if threading.current_thread() is thread or not thread.is_alive():
        return True
    thread.join(STOP_S)
    if thread.is_alive():
        jsonlog.event(
            logging.getLogger(__name__),
            logging.WARNING,
            "thread_not_stopped",
            f"{name}: the thread did not stop within {STOP_S:g} s; what it uses stays open",
        )
        return False
    return True
