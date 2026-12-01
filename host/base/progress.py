"""This machine's build steps, for hwc.serve.progress (which tells the pages waiting for the session).

The served machine's build (host/served/realbuild.py build, host/served/realwarm.py) says its steps (plan()) and marks each as it
starts (step()); only the thread a teller is set on reports (the server's build, in its executor)."""

from __future__ import annotations

from hwc.serve import progress as _progress
from hwc.serve.progress import told

# what a first use would otherwise build, then the machine
DRIVE_MODELS, STREAM_FILTER, OPEN, PLANNER = "drive models", "stream filter", "opening the machine", "planner"
STEPS = (DRIVE_MODELS, STREAM_FILTER, OPEN, PLANNER)

__all__ = ["DRIVE_MODELS", "OPEN", "PLANNER", "STEPS", "STREAM_FILTER", "plan", "step", "told"]


def plan(steps: tuple[str, ...] = STEPS) -> None:
    """The steps this build takes from here, in order (each one of STEPS)."""
    _progress.plan(steps, STEPS)


def step(name: str) -> None:
    """The build starts step `name` (one of STEPS), told if this thread has a teller."""
    _progress.step(name, STEPS)
