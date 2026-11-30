"""This machine's build steps, for hwc.serve.progress (which tells the pages waiting for the session).

The live session's build says which steps it will take (plan(): a restore reads the snapshot after building, a cold boot
does not) and marks each as it starts (step()); only the thread a teller is set on reports (the server's build, in its
executor): a session rebuilding itself later (host/clock.py: a restart) tells no one. A step a build skips (a powered
machine does not fall) is skipped: the next one says where it is.

Measured on felix (cold build, 3.0 s): plant 0.27 s, the fall 0.4 s, the motion models 0.19 s, the ball's delay fit 0.82 s,
the motion space 1.36 s."""

from __future__ import annotations

from hwc.serve import progress as _progress
from hwc.serve.progress import told

CHECK, RESTORE = "checking the snapshot", "restoring the snapshot"
BUILD = ("plant", "falling onto the stops", "motion models", "ball delay fit", "motion space")  # host/live.py _build
# the served machine's (host/served/realrig.py build, host/served/realwarm.py): what a first use would otherwise build, then the machine
DRIVE_MODELS, STREAM_FILTER, OPEN, PLANNER = "drive models", "stream filter", "opening the machine", "planner"
REAL = (DRIVE_MODELS, STREAM_FILTER, OPEN, PLANNER)
STEPS = (CHECK, *BUILD, RESTORE, *REAL)

__all__ = ["BUILD", "CHECK", "DRIVE_MODELS", "OPEN", "PLANNER", "REAL", "RESTORE", "STEPS", "STREAM_FILTER", "plan", "step", "told"]


def plan(steps: tuple[str, ...]) -> None:
    """The steps this build takes from here, in order (each one of STEPS)."""
    _progress.plan(steps, STEPS)


def step(name: str) -> None:
    """The build starts step `name` (one of STEPS), told if this thread has a teller."""
    _progress.step(name, STEPS)
