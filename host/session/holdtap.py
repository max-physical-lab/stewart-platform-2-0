"""The per-tick record a level hold needs (ident/step_level.py RECIPE, host/cal/levelhold.py): the host's own ball estimate and the setpoints it
sent, taken off the tick the way host/tapes/runlog.py's Recorder takes them (the host's `tick` wrapped on the instance), and written as one
`hold_<tag>_<k>.npz` when the trial ends: t (s from the release), cmd (n × 6 setpoints), est_pos, est_vel (n × 2, the filter's own ball
estimate: control/estimator.py BallKF.x[:, 0], [:, 1]) and trim (6, the host's Host.trim in force: its zero error and the drives' backlash at the setpoint, host/session/host.py _trim_target; zeros before
a calibration). The rows are kept as columns (host/tapes/columns.py `Floats`, the Recorder's one owner), not a tuple per tick (#503)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from core import durable
from host.session.modes import Balance
from host.tapes.columns import Floats


SETTLED_MM_S = 20.0  # mm/s: the ball counts as released-and-settled below this (a proposed value)


class HoldTap:
    def __init__(self) -> None:
        self._t = Floats()  # per tick: host s
        self._cmd, self._pos, self._vel = Floats(), Floats(), Floats()  # per tick: the setpoint (6), the ball's estimate position and velocity (2 each)
        self.host = None

    def attach(self, host) -> HoldTap:
        tick = host.tick
        self.host = host

        def tick_(t, status):
            q = tick(t, status)
            x = host.mode.est.x if isinstance(host.mode, Balance) else None  # (the balance's estimate; no other mode has one)
            if x is None:  # no estimate yet: the frame has not come (NaN: the analyser counts it as no estimate)
                pos = vel = np.full(2, np.nan)
            else:
                x = np.asarray(x, float)
                pos, vel = x[:, 0], x[:, 1]
            self._t.add(t)
            self._cmd.add(host.setpoint)
            self._pos.add(pos)
            self._vel.add(vel)
            return q

        host.tick = tick_
        return self

    def detach(self) -> None:
        if self.host is not None:
            self.host.__dict__.pop("tick", None)

    def release_time(self, tol: float = SETTLED_MM_S) -> float | None:
        """The release proposed from the record (the release is not observable on the real machine): the first tick whose
        estimate is there and whose speed is under `tol` mm/s, else None. Unverified against the sim's own release."""
        t, pos, vel = self._t.arr(), self._pos.arr(2), self._vel.arr(2)
        settled = np.isfinite(pos).all(axis=1) & np.isfinite(vel).all(axis=1) & (np.hypot(vel[:, 0], vel[:, 1]) < tol)
        first = np.flatnonzero(settled)
        return float(t[first[0]]) if first.size else None

    def save(self, path: Path, t0: float, trim) -> Path:
        """The hold's file (ValueError: no tick was taken). `t0`: the release (link s): the file's t counts from it."""
        if not len(self._t):
            raise ValueError(f"{path.name}: no tick was recorded: nothing to write")
        t, cmd, pos, vel = self._t.arr() - t0, self._cmd.arr(6), self._pos.arr(2), self._vel.arr(2)
        path.parent.mkdir(parents=True, exist_ok=True)
        durable.write_file(path, lambda fh: np.savez(fh, t=t, cmd=cmd, est_pos=pos, est_vel=vel, trim=np.zeros(6) if trim is None else np.asarray(trim, float)))
        return path
