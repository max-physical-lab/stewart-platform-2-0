"""The host's command continuity across its own source switches (#384, #361).

The host commands either the mode's pose, or the cranks it holds while lost (the last command), or the drives' reads (power off, the
first tick on, the found pose). While the drives are on, the last command and the reads differ by the drives' tracking residual, 0.06-0.08°
measured at a still Hold (#384): a switch between sources is therefore a step of that residual in one tick. The acceleration guard reads
that step as 6,000-40,000 deg/s² and stops the host (host/served/realrun.py). The switch is made continuous instead: the difference to the
last command is an offset, which the trim's ramp (host/rules/level.py `ramp`, at RAMP_ACC: the trim's share of the cap) takes out. A
difference above SWITCH_MAX is not a tracking residual; it is passed through as it is, and the guards decide. Every switch while driven,
taken out or passed on, is kept (`switches`, `last`) for the runner's log (host/served/realrun.py `source_switch`): nothing is absorbed unseen.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from host.base.linkvocab import Status
from host.rules.level import ramp

# rad: a switch whose difference is larger is not a held tracking residual. A switch happens while the cranks are held (lost: the last
# command; power on: the reads), so its bound is the held one, T_hold = 2 x q99 of the held per-run max |e| (host/base/rigdata.py, 196 runs:
# p99 0.228, max 0.276 deg); #384's measured residual, 0.0625°, is under it.
SWITCH_MAX = np.radians(0.46)


class SourceSwitch:
    """Continuity of the sent angles across the host's switches of source (one per host, while the board may admit them: Host.admitting)."""

    def __init__(self, rate: float):
        self.rate = float(rate)
        self.reset()

    def reset(self) -> None:
        self.label: tuple | None = None  # the last tick's source (the caller's label), None: not driven
        self.last: np.ndarray | None = None  # the last angles sent
        self.t: float | None = None
        self.off: np.ndarray | None = None  # the offset still to take out (rad per crank)
        self.v: np.ndarray | None = None  # its speed (rad/s per crank)

    switches = 0  # every switch while driven, counted for the runner's log (not reset with the rest: the log follows the count)
    seen: dict | None = (
        None  # the last one: {t, src (from, to), d_deg (last command - the new source, per crank), taken (offset or passed on)}
    )

    def __call__(self, q: np.ndarray, label: tuple, on: bool, t: float) -> np.ndarray:
        """The angles to send for the tick at t: q from the source `label`, with the drives on (`on`). Not on: nothing is continued, but
        what was sent is kept: the board turns on before the host hears it, and it has already taken those targets (#1377: at 5856 deg/s²
        the step from them to the first hold faulted it). So the first tick driven continues from the last angles sent, whatever their
        source, like any other switch."""
        if not on:
            self.reset()
            self.label, self.last, self.t = label, np.array(q, float), t
            return q
        dt = (
            1 / self.rate if self.t is None else min(max(t - self.t, 0.0), 4 / self.rate)
        )  # (a stall is not a leap: as the trim's ramp)
        if self.last is None:  # nothing sent yet: nothing to be continuous with
            self.label, self.last, self.t = label, np.array(q, float), t
            return q
        if label != self.label:
            d = self.last - np.asarray(q, float)
            taken = bool(
                np.abs(d).max() <= SWITCH_MAX
            )  # (not `<=` on NaN: a non-finite one is passed on, to the guards)
            self.off, self.v = (d, None) if taken else (None, None)  # (a larger one is passed on, to the guards)
            self.switches += 1
            self.seen = {
                "t": t,
                "src": [list(self.label or ()), list(label)],
                "d_deg": np.round(np.degrees(d), 4).tolist(),
                "taken": taken,
            }
            self.label = label
        if self.off is not None:
            self.off, self.v = ramp(self.off, None, dt, self.v)
        sent = q if self.off is None else np.asarray(q, float) + self.off
        self.last, self.t = np.array(sent, float), t
        return sent


def tick(self: Any, t: float, status: Status) -> np.ndarray:
    """Host.tick (host/session/host.py: `tick = tick`): the host's tick at t, its sent angles made continuous. The source of a tick is its
    mode branch or its truth branch, and whether the pose is lost (the held cranks, the found reads). `self._tick` makes the angles."""
    prev = self.admitting
    q = self._tick(t, status)
    # Continued from enabling on: the board admits targets from its ON, which the host hears a STATUS later (#1377). ON heard is a switch
    # of its own: that STATUS's read may find the carried one overshot (job 33590: 0.0074°, 5278 deg/s² on the board), a step within
    # the truth branch that is taken out like any other switch's. Enabling is the host's own word too (Host.energizing: from its Enable
    # request), as its newest STATUS may still say off while the board is on (#1500).
    driven = prev and self.admitting
    return self.switch(q, (self.path == "mode", self.lost is None, self.power == "on"), driven, t)
