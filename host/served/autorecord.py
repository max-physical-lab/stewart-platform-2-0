"""What the automatic recording (host/served/realsessionrec.py) keeps and whether it is on. It keeps the stretches in which the machine moved:
`Motion` watches the cranks as read and says from when to when; a stretch with no motion leaves no file. A stop by a guard or a fault counts
as motion, so what led to it is kept even when nothing moved. `Switch` is the person's on or off, kept over a restart of the hub, one file a
machine kind."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from core import paths
from hwc.ops import durable

MOVED = math.radians(
    0.3
)  # rad of a crank (0.6 mm at the plate, crank 108.6 mm): the least that is motion; a hold's own ripple reads under 0.1 deg
LEAD_S = 2.0  # s kept before the first motion
TAIL_S = 2.0  # s kept after the last
STILL_S = 5.0  # s without motion that end a stretch: a routine's own short rests do not cut it in two
STOPS = ("fault", "stopped")


class Motion:
    """Host times (s) of the first and the last motion seen. Creep counts: the reads are compared with where they last counted, not with the pass before."""

    def __init__(self) -> None:
        self.first: float | None = None
        self.last = -math.inf
        self._from: np.ndarray | None = None
        self._state: str | None = None

    def see(self, t: float, q, state: str) -> None:
        now = np.array(q, float)
        stopped = state in STOPS and self._state is not None and self._state not in STOPS
        self._state = state
        if self._from is None:
            self._from = now
        elif not np.any(np.abs(now - self._from) >= MOVED) and not stopped:
            return
        else:
            self._from = now
            self.first = t if self.first is None else self.first
            self.last = t

    def over(self, t: float) -> bool:
        """It moved, and has been still for STILL_S."""
        return self.first is not None and t - self.last > STILL_S

    def span(self) -> tuple[float, float] | None:
        """What to keep, host s; None: nothing moved."""
        return None if self.first is None else (self.first - LEAD_S, self.last + TAIL_S)


class Switch:
    def __init__(self, kind: str, default: bool) -> None:
        self._path = Path(paths.state_dir()) / f"autorecord.{kind}.json"
        self.on = default
        try:
            self.on = json.loads(self._path.read_text())["on"] is True
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError):
            return  # (an unreadable choice is no choice: the machine's default, which the page shows)

    def set(self, on: bool) -> None:
        """ValueError, the switch as it was: the choice could not be kept."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            durable.replace_file(self._path, json.dumps({"on": on}).encode())
        except OSError as e:
            raise ValueError(f"rec auto: the choice could not be saved: {e}") from e
        self.on = on
