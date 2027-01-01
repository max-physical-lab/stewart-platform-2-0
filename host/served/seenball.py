"""The size of the other ball a trial last saw (control/ballgate.py BallSize), kept across trials and hub restarts, so the next trial reads that ball
from its first sighting instead of learning it again. An observation, not a calibration: every trial goes on judging what it sees and writes over it."""

from __future__ import annotations

import json
from pathlib import Path

from core import paths
from hwc.ops.durable import replace_file


def path(kind: str) -> Path:
    """The real machine's file, or the emulator's."""
    return paths.state_dir() / ("seen_ball.json" if kind == "real" else "seen_ball.emu.json")


def load(kind: str) -> float | None:
    try:
        return float(json.loads(path(kind).read_text())["radius_mm"])
    except (OSError, ValueError, KeyError, TypeError):  # (none yet, or not this code's: the trial learns the ball)
        return None


def keep(kind: str, radius_mm: float) -> None:
    replace_file(path(kind), json.dumps({"radius_mm": round(radius_mm, 2)}).encode())
