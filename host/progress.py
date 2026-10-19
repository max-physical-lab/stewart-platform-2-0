"""The live session's build, told step by step (host/warming.py tells the
pages waiting for their hello). The build marks where it is with step(); only
the thread a teller is set on reports (the server's build, in its executor):
a session rebuilding itself later (host/clock.py: a restart) tells no one.
Steps it skips (a powered machine does not fall, a cold boot restores
nothing) are skipped: the next one says where it is.

Measured on felix (cold build, 3.0 s): plant 0.27 s, the fall 0.4 s, the
motion models 0.19 s, the ball's delay fit 0.82 s, the motion space 1.36 s."""

from __future__ import annotations

import threading
from contextlib import contextmanager

STEPS = ("checking the snapshot", "plant", "falling onto the stops", "motion models", "ball delay fit",
         "motion space", "restoring the snapshot")
_here = threading.local()


def step(name: str) -> None:
    """The build starts step `name` (one of STEPS), told if this thread has a teller."""
    if name not in STEPS:
        raise ValueError(f"build step {name!r}: one of {STEPS}")
    tell = getattr(_here, "tell", None)
    if tell is not None:
        tell(name)


@contextmanager
def told(tell):
    """Within it, this thread's build steps go to tell(name)."""
    _here.tell = tell
    try:
        yield
    finally:
        _here.tell = None
