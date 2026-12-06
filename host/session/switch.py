"""The host's command continuity across its own source switches (#384, #361).

The host commands either the mode's pose, or the cranks it holds while lost (the last command), or the drives' reads (power off, the
first tick on, the found pose). While the drives are on, the last command and the reads differ by the drives' tracking residual, 0.06-0.08°
measured at a still Hold (#384): a switch between sources is therefore a step of that residual in one tick. The acceleration guard reads
that step as 6,000-40,000 deg/s² and stops the host (host/served/realrun.py). The switch is made continuous instead: the difference to the
last command is an offset, which the trim's ramp (host/rules/level.py `ramp`, at RAMP_ACC: the trim's share of the cap) takes out. A
difference above SWITCH_MAX is not a tracking residual; it is passed through as it is, and the guards decide.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from host.link.wiremsg import Status
from host.rules.level import ramp

SWITCH_MAX = np.radians(1.0)  # rad: a switch whose difference is larger is not a tracking residual (measured: 0.0625°, #384)


class SourceSwitch:
    """Continuity of the sent angles across the host's switches of source (one per host, the drives' on-time only)."""

    def __init__(self, rate: float):
        self.rate = float(rate)
        self.reset()

    def reset(self) -> None:
        self.label: tuple | None = None  # the last tick's source (the caller's label), None: not driven
        self.last: np.ndarray | None = None  # the last angles sent
        self.t: float | None = None
        self.off: np.ndarray | None = None  # the offset still to take out (rad per crank)
        self.v: np.ndarray | None = None  # its speed (rad/s per crank)

    def __call__(self, q: np.ndarray, label: tuple, on: bool, t: float) -> np.ndarray:
        """The angles to send for the tick at t: q from the source `label`, with the drives on (`on`). Not on: nothing is continued."""
        if not on:
            self.reset()
            return q
        dt = 1 / self.rate if self.t is None else min(max(t - self.t, 0.0), 4 / self.rate)  # (a stall is not a leap: as the trim's ramp)
        if self.last is None:  # the first tick on: the reads are the truth (host/session/host.py), nothing to be continuous with
            self.label, self.last, self.t = label, np.array(q, float), t
            return q
        if label != self.label:
            d = self.last - np.asarray(q, float)
            self.off, self.v = (d, None) if np.abs(d).max() <= SWITCH_MAX else (None, None)  # (a larger one is passed on, to the guards)
            self.label = label
        if self.off is not None:
            self.off, self.v = ramp(self.off, None, dt, self.v)
        sent = q if self.off is None else np.asarray(q, float) + self.off
        self.last, self.t = np.array(sent, float), t
        return sent


def tick(self: Any, t: float, status: Status) -> np.ndarray:
    """Host.tick (host/session/host.py: `tick = tick`): the host's tick at t, its sent angles made continuous. The source of a tick is its
    mode branch or its truth branch, and whether the pose is lost (the held cranks, the found reads). `self._tick` makes the angles."""
    prev = self.power
    q = self._tick(t, status)
    return self.switch(q, (self.path == "mode", self.lost is None), prev == "on" and self.power == "on", t)
