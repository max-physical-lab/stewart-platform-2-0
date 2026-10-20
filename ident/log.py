"""What a run leaves for the estimators: the host's own records, the same on the simulated and the real machine.

`Recorder.attach(host)` taps a Host (host/host.py: both machines run it): per tick the host time, the crank angles
it sent, its setpoint, and the encoders' reads (each drive's G474 stamp and angle; `theta` maps stamps to host
time: host/clocksync.py); per camera frame the host time it arrived (`ready`: the host stamps a frame when it receives it) and the pixels (`px`, one row a marker or the
ball). A frame's exposure time is not known on the real machine (it is the latency being identified): the sim
adds it as `truth_t` for the tests only. Estimators read `Run`'s arrays, never the host.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import json
from pathlib import Path

import numpy as np


@dataclass
class Run:
    tick_t: np.ndarray  # host s, per tick
    sent: np.ndarray  # (n, 6) crank rad sent
    setpoint: np.ndarray  # (n, 6) mm, deg: the host's pose setpoint
    read_t: np.ndarray  # (n, 6) host s each drive's last read was taken (G474 stamp − theta)
    read_q: np.ndarray  # (n, 6) crank rad read (as the encoders say: the host's trim not applied)
    frame_t: np.ndarray  # host s each camera frame arrived
    frame_px: list  # per frame, pixels (k, 2) or None (not seen)
    frame_truth_t: np.ndarray = field(default_factory=lambda: np.zeros(0))  # sim only: the exposure time (host s)
    meta: dict = field(default_factory=dict)

    def save(self, path) -> None:
        """One .npz: the arrays, the frames' pixels as (frame, marker, 2) with NaN where a frame saw nothing."""
        k = max((len(p) for p in self.frame_px if p is not None), default=1)
        px = np.full((len(self.frame_px), k, 2), np.nan)
        for i, p in enumerate(self.frame_px):
            if p is not None:
                px[i, :len(p)] = p
        np.savez_compressed(Path(path), tick_t=self.tick_t, sent=self.sent, setpoint=self.setpoint, read_t=self.read_t,
                            read_q=self.read_q, frame_t=self.frame_t, frame_px=px, frame_truth_t=self.frame_truth_t,
                            meta=json.dumps(self.meta))

    @classmethod
    def load(cls, path) -> Run:
        d = np.load(Path(path))
        px = [None if np.isnan(p).all() else p[~np.isnan(p).any(1)] for p in d["frame_px"]]
        return cls(d["tick_t"], d["sent"], d["setpoint"], d["read_t"], d["read_q"], d["frame_t"], px,
                   d["frame_truth_t"], json.loads(str(d["meta"])))

    def reads(self, leg: int) -> tuple[np.ndarray, np.ndarray]:
        """(host s, rad) of leg's distinct reads."""
        t, q = self.read_t[:, leg], self.read_q[:, leg]
        keep = np.r_[True, np.diff(t) > 0] & np.isfinite(t)
        return t[keep], q[keep]


class Recorder:
    def __init__(self) -> None:
        self.tick: list = []
        self.frames: list = []

    def attach(self, host) -> Recorder:
        tick, frame = host.tick, host.frame

        def tick_(t, status):
            q = tick(t, status)
            self.tick.append((t, np.array(q), host.setpoint.copy(), status.t - host.sync.theta, status.q.copy()))
            return q

        def frame_(f):
            self.frames.append((f.ready, getattr(f, "marks", None) if getattr(f, "marks", None) is not None else
                                (None if f.px is None else np.asarray(f.px)[None]), f.t))
            return frame(f)

        host.tick, host.frame = tick_, frame_
        return self

    def run(self, **meta) -> Run:
        t, sent, sp, rt, rq = (np.array(c) for c in zip(*self.tick))
        return Run(t, sent, sp, rt, rq, np.array([f[0] for f in self.frames]), [f[1] for f in self.frames],
                   np.array([f[2] for f in self.frames]), meta)
