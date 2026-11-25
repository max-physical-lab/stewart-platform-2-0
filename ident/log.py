"""What a run leaves for the estimators: the host's own records, the same on the simulated and the real machine.

`Recorder.attach(host)` taps a Host (host/host.py: both machines run it): per tick the host time, the crank angles
it sent, its setpoint, and the encoders' reads (each drive's G474 stamp and angle, and the clock fit's `theta` that
maps stamps to host time: host/clocksync.py); per camera frame the host time it arrived (`ready`: the host stamps a frame when it receives it) and the pixels (`px`, one row a marker or the
ball). A frame's exposure time is not known on the real machine (it is the latency being identified): the sim
adds it as `truth_t` for the tests only. Estimators read `Run`'s arrays, never the host. What a read is, how often and how fresh they come, and whether a drive
follows are Run's methods (ident/reads.py holds the definitions once; the co-simulation's bench/read_cadence.py uses the same).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import json
from pathlib import Path

import numpy as np

from . import reads as rd


@dataclass
class Run:
    tick_t: np.ndarray  # host s, per tick
    sent: np.ndarray  # (n, 6) crank rad sent
    setpoint: np.ndarray  # (n, 6) mm, deg: the host's pose setpoint
    stamp: np.ndarray  # (n, 6) G474 s each drive's last read was taken: what identifies a read (it moves only on a new one)
    theta: np.ndarray  # (n,) s: the clock fit's G474 time − host time at each tick (it moves every STATUS: not an identity)
    read_q: np.ndarray  # (n, 6) crank rad read (as the encoders say: the host's trim not applied)
    frame_t: np.ndarray  # host s each camera frame arrived
    frame_px: list  # per frame, pixels (k, 2) or None (not seen)
    frame_truth_t: np.ndarray = field(default_factory=lambda: np.zeros(0))  # sim only: the exposure time (host s)
    meta: dict = field(default_factory=dict)
    exact: bool = True  # False: a legacy file, which kept only `stamp − theta` (as `stamp`, theta 0): a read is a jump (rd.LEGACY_JUMP)

    @property
    def read_t(self) -> np.ndarray:
        """(n, 6) host s each drive's last read was taken."""
        return self.stamp - self.theta[:, None]

    @property
    def tol(self) -> float:
        return 0.0 if self.exact else rd.LEGACY_JUMP

    def save(self, path) -> None:
        """One .npz: the arrays, the frames' pixels as (frame, marker, 2) with NaN where a frame saw nothing."""
        k = max((len(p) for p in self.frame_px if p is not None), default=1)
        px = np.full((len(self.frame_px), k, 2), np.nan)
        for i, p in enumerate(self.frame_px):
            if p is not None:
                px[i, :len(p)] = p
        np.savez_compressed(Path(path), tick_t=self.tick_t, sent=self.sent, setpoint=self.setpoint, stamp=self.stamp, theta=self.theta,
                            read_q=self.read_q, frame_t=self.frame_t, frame_px=px, frame_truth_t=self.frame_truth_t,
                            meta=json.dumps(self.meta))

    @classmethod
    def load(cls, path) -> Run:
        d = np.load(Path(path))
        px = [None if np.isnan(p).all() else p[~np.isnan(p).any(1)] for p in d["frame_px"]]
        exact = "stamp" in d.files
        stamp, theta = (d["stamp"], d["theta"]) if exact else (d["read_t"], np.zeros(len(d["tick_t"])))
        return cls(d["tick_t"], d["sent"], d["setpoint"], stamp, theta, d["read_q"], d["frame_t"], px,
                   d["frame_truth_t"], json.loads(str(d["meta"])), exact)

    def reads(self, leg: int) -> tuple[np.ndarray, np.ndarray]:
        """(host s, rad) of leg's distinct reads: each once, at the host time its stamp maps to when it first came."""
        keep = rd.fresh(self.stamp[:, leg], self.tol)
        return self.read_t[keep, leg], self.read_q[keep, leg]

    def intervals_ms(self, leg: int, skip: float = 1.0) -> np.ndarray:
        """Spacing (ms) of leg's reads, G474 time; the first `skip` s of the run left out (the stream is starting)."""
        return rd.intervals_ms(self.stamp[:, leg], self.tol, self.tick_t > self.tick_t[0] + skip)

    def cadence(self, skip: float = 1.0) -> list[np.ndarray]:
        """Per leg `intervals_ms`; `reads.cadence` / `reads.line` give the rhythm (Hz, spread, short/long alternation)."""
        return [self.intervals_ms(i, skip) for i in range(self.sent.shape[1])]

    def stale(self, leg: int, limit: float = rd.READ_FRESH, skip: float = 1.0) -> float:
        """Share of the ticks (after `skip` s) at which leg's newest read was older than `limit` s (the firmware's FW_READ_FRESH)."""
        t, _ = self.reads(leg)
        a = rd.ages(t, self.tick_t[self.tick_t > self.tick_t[0] + skip])
        return float(np.mean(a[np.isfinite(a)] > limit))

    def follow_stalls(self, leg: int, t0: float = -np.inf, t1: float = np.inf) -> list[float]:
        """Host times in [t0, t1] where the firmware's follow check (rd.follow_stalls) would call leg a drive that does not follow."""
        t, q = self.reads(leg)
        k = (t >= t0) & (t <= t1)
        return rd.follow_stalls(t[k], q[k], self.tick_t, self.sent[:, leg])


class Recorder:
    def __init__(self) -> None:
        self.tick: list = []
        self.frames: list = []

    def attach(self, host) -> Recorder:
        tick, frame = host.tick, host.frame

        def tick_(t, status):
            q = tick(t, status)
            self.tick.append((t, np.array(q), host.setpoint.copy(), status.t.copy(), host.sync.theta, status.q.copy()))
            return q

        def frame_(f):
            self.frames.append((f.ready, getattr(f, "marks", None) if getattr(f, "marks", None) is not None else
                                (None if f.px is None else np.asarray(f.px)[None]), f.t))
            return frame(f)

        host.tick, host.frame = tick_, frame_
        return self

    def run(self, **meta) -> Run:
        t, sent, sp, st, th, rq = (np.array(c) for c in zip(*self.tick))
        return Run(t, sent, sp, st, th, rq, np.array([f[0] for f in self.frames]), [f[1] for f in self.frames],
                   np.array([f[2] for f in self.frames]), meta)
