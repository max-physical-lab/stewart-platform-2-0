"""The live session's build, told step by step (host/warming.py tells the
pages waiting for their hello). The build says which steps it will take
(plan(): a restore reads the snapshot after building, a cold boot does not)
and marks each as it starts (step()); only the thread a teller is set on
reports (the server's build, in its executor): a session rebuilding itself
later (host/clock.py: a restart) tells no one. A step a build skips (a
powered machine does not fall) is skipped: the next one says where it is.

Measured on felix (cold build, 3.0 s): plant 0.27 s, the fall 0.4 s, the
motion models 0.19 s, the ball's delay fit 0.82 s, the motion space 1.36 s."""

from __future__ import annotations

import threading
from contextlib import contextmanager

CHECK, RESTORE = "checking the snapshot", "restoring the snapshot"
BUILD = ("plant", "falling onto the stops", "motion models", "ball delay fit", "motion space")  # host/live.py _build
STEPS = (CHECK, *BUILD, RESTORE)
_here = threading.local()


def plan(steps: tuple[str, ...]) -> None:
    """The steps this build takes from here, in order (each one of STEPS)."""
    if bad := [s for s in steps if s not in STEPS]:
        raise ValueError(f"build steps {bad}: each one of {STEPS}")
    if (teller := getattr(_here, "teller", None)) is not None:
        teller.plan(tuple(steps))


def step(name: str) -> None:
    """The build starts step `name` (one of STEPS), told if this thread has a teller."""
    if name not in STEPS:
        raise ValueError(f"build step {name!r}: one of {STEPS}")
    if (teller := getattr(_here, "teller", None)) is not None:
        teller.step(name)


@contextmanager
def told(teller):
    """Within it, this thread's build plans and steps go to teller.plan(steps) and teller.step(name)."""
    _here.teller = teller
    try:
        yield
    finally:
        _here.teller = None
