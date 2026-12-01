"""The per-tick record a level hold needs (ident/step_level.py RECIPE, host/cal/levelhold.py): the host's own ball estimate and the setpoints it
sent, taken off the tick the way host/tapes/runlog.py's Recorder takes them (the host's `tick` wrapped on the instance), and written as one
`hold_<tag>_<k>.npz` when the trial ends: t (s from the release), cmd (n × 6 setpoints), est_pos, est_vel (n × 2, the filter's own ball
estimate: control/estimator.py BallKF.x[:, 0], [:, 1]) and trim (6, the host's Host.trim in force: its zero error and the drives' backlash at the setpoint, host/session/host.py _trim_target; zeros before
a calibration)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from core import durable
from host.session.modes import Balance


SETTLED_MM_S = 20.0  # mm/s: the ball counts as released-and-settled below this (a proposed value)


class HoldTap:
    def __init__(self) -> None:
        self.rows: list[tuple[float, np.ndarray, np.ndarray, np.ndarray]] = []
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
                pos, vel = np.asarray(x, float)[:, 0].copy(), np.asarray(x, float)[:, 1].copy()
            self.rows.append((t, np.array(host.setpoint, float), pos, vel))
            return q

        host.tick = tick_
        return self

    def detach(self) -> None:
        if self.host is not None:
            self.host.__dict__.pop("tick", None)

    def release_time(self, tol: float = SETTLED_MM_S) -> float | None:
        """The release proposed from the record (the release is not observable on the real machine): the first tick whose
        estimate is there and whose speed is under `tol` mm/s, else None. Unverified against the sim's own release."""
        for t, _, pos, vel in self.rows:
            if np.isfinite(pos).all() and np.isfinite(vel).all() and np.hypot(*vel) < tol:
                return float(t)
        return None

    def save(self, path: Path, t0: float, trim) -> Path:
        """The hold's file (ValueError: no tick was taken). `t0`: the release (link s): the file's t counts from it."""
        if not self.rows:
            raise ValueError(f"{path.name}: no tick was recorded: nothing to write")
        t, cmd, pos, vel = (np.array(c) for c in zip(*self.rows, strict=True))
        path.parent.mkdir(parents=True, exist_ok=True)
        durable.write_file(path, lambda fh: np.savez(fh, t=t - t0, cmd=cmd, est_pos=pos, est_vel=vel,
                                                     trim=np.zeros(6) if trim is None else np.asarray(trim, float)))
        return path
