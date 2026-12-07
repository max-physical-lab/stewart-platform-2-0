"""What a run leaves for the estimators: the host's own records, the same on the simulated and the real machine.

`Recorder.attach(host)` taps a Host (host/session/host.py: both machines run it): per tick the host time, the crank angles
it sent, its setpoint, and the encoders' reads (each drive's G474 stamp and angle, and the clock fit's `theta` that
maps stamps to host time: host/clock/model.py); per camera frame the host time it arrived (`ready`: the host stamps a frame when it receives it) and the pixels (`px`, one row a marker or the
ball). A frame's exposure time is not known on the real machine (it is the latency being identified): the sim
adds it as `truth_t` for the tests only. Estimators read `Run`'s arrays, never the host. What a read is, how often and how fresh they come, and whether a drive
follows are Run's methods (host/link/reads.py holds the definitions once).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import json
from pathlib import Path

import numpy as np

from core import durable
from host.link import reads as rd
from host.machine.machine import MachineView
from host.sense.marker import MarkFrame, pad
from host.tapes import tape as _tape


FIELDS = ("f5_deferred", "f5_clipped", "stray", "bad_crc", "tx_refused")  # the core's lifetime counters, one each per frame
LEG_FIELDS = ("asks", "misses", "skips", "slips", "giveups")  # each leg's, six each; giveups: the reader gave up on a read (lifetime)
BUS_FIELDS = ("tec0", "tec1", "rec0", "rec1")  # each CAN bus's FDCAN error counters (now, not lifetime: TEC 0-255, REC 0-127)


@dataclass
class Health:
    """The G474's HEALTH frames (10 Hz, host/link/wire.py HealthMsg) over one run: the host time each arrived and the counters as they
    stood, lifetime since its boot (low 32 bits). `present` False: no counts were recorded (the simulation has no G474, or a file from
    before the frames existed): the arrays are empty, never zeros."""

    present: bool
    t: np.ndarray  # (n,) host s
    core: dict  # FIELDS -> (n,) uint32
    leg: dict  # LEG_FIELDS -> (n, 6) uint32

    @classmethod
    def of(cls, frames: list) -> Health:
        t = np.array([x[0] for x in frames], float)  # (a G474 with no frame yet in the run: present, empty)
        core = {f: np.array([getattr(m, f) for _, m in frames], np.uint32) for f in FIELDS}
        core |= {f"{k}{b}": np.array([getattr(m, k)[b] for _, m in frames], np.uint32) for k in ("tec", "rec") for b in range(2)}
        leg = {f: np.array([getattr(m, f) for _, m in frames], np.uint32).reshape(len(frames), 6) for f in LEG_FIELDS}
        return cls(True, t, core, leg)

    @classmethod
    def absent(cls) -> Health:
        return cls(False, np.zeros(0), {f: np.zeros(0, np.uint32) for f in FIELDS + BUS_FIELDS}, {f: np.zeros((0, 6), np.uint32) for f in LEG_FIELDS})


@dataclass
class RunLog:
    tick_t: np.ndarray  # host s, per tick
    sent: np.ndarray  # (n, 6) crank rad sent
    setpoint: np.ndarray  # (n, 6) mm, deg: the host's pose setpoint
    stamp: np.ndarray  # (n, 6) G474 s each drive's last read was taken: what identifies a read (it moves only on a new one)
    theta: np.ndarray  # (n,) s: the clock fit's G474 time − host time at each tick (it moves every STATUS: not an identity)
    read_q: np.ndarray  # (n, 6) crank rad read (as the encoders say: the host's trim not applied)
    frame_t: np.ndarray  # host s each camera frame arrived
    frame_px: list  # per frame, pixels (k, 2) or None (not seen)
    health: Health  # the G474's HEALTH frames over the run (required: a run says what its machine reported, or that it has no firmware)
    frame_truth_t: np.ndarray = field(
        default_factory=lambda: np.zeros(0)
    )  # the exposure time (host s): the simulated camera's true one; REAL's, arrival − τ (meta.camera.tau_s)
    meta: dict = field(default_factory=dict)
    exact: bool = True  # False: a legacy file, which kept only `stamp − theta` (as `stamp`, theta 0): a read is a jump (rd.LEGACY_JUMP)
    sent_log: list | None = None  # the runner's (link s, crank angles) per tick, when the run had one (a tape's `sent` events)
    trim: np.ndarray | None = None  # (6,) crank rad: the host's trim at the run's end (a tape's `end`; None: none kept). The host's angles are read_q + trim
    frame_pose: list = field(
        default_factory=list
    )  # per frame, the plate pose (6, mm and deg, the host's frame) it carries: REAL's, the camera's own measurement (camd's
    # pixels through the judge); SIM's, the twin's at the exposure (host/served/simcam.py). None: none for that frame; empty list: none kept (#423)
    frame_simulated: bool = False  # the frames are the simulated machine's (their pixels and pose are the twin's, not a camera's): the tape's `simulated`

    def host_reads(self, leg: int) -> tuple[np.ndarray, np.ndarray]:
        """`reads` in the host's frame (read_q + trim: what the hub drives, judges and shows; host/session/host.py tick). The trim is the run's
        end one: a trim that moved during the run (vision Follow's increments, ≤ a few tenths of a degree) is not on the tape."""
        t, q = self.reads(leg)
        return t, q + (0.0 if self.trim is None else float(self.trim[leg]))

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
                px[i, : len(p)] = p
        durable.write_file(
            Path(path),
            lambda fh: np.savez_compressed(
                fh,
                tick_t=self.tick_t,
                sent=self.sent,
                setpoint=self.setpoint,
                stamp=self.stamp,
                theta=self.theta,
                read_q=self.read_q,
                frame_t=self.frame_t,
                frame_px=px,
                frame_truth_t=self.frame_truth_t,
                meta=json.dumps(self.meta),
                h_present=self.health.present,
                h_t=self.health.t,
                **{f"h_{f}": v for f, v in self.health.core.items()},
                **{f"h_{f}": v for f, v in self.health.leg.items()},
            ),
        )

    @classmethod
    def load(cls, path) -> RunLog:
        d = np.load(Path(path))
        px = [None if np.isnan(p).all() else p for p in d["frame_px"]]  # (the board's ids stay put: NaN is an unseen corner)
        exact = "stamp" in d.files
        stamp, theta = (d["stamp"], d["theta"]) if exact else (d["read_t"], np.zeros(len(d["tick_t"])))
        # (a file from before the bus counters or the giveups has no h_tec0 / h_giveups: it says it has none, not zeros)
        ok = "h_present" in d.files and "h_tec0" in d.files and "h_giveups" in d.files
        health = (
            Health(bool(d["h_present"]), d["h_t"], {f: d[f"h_{f}"] for f in FIELDS + BUS_FIELDS}, {f: d[f"h_{f}"] for f in LEG_FIELDS})
            if ok
            else Health.absent()
        )
        return cls(
            d["tick_t"],
            d["sent"],
            d["setpoint"],
            stamp,
            theta,
            d["read_q"],
            d["frame_t"],
            px,
            health,
            d["frame_truth_t"] if "frame_truth_t" in d.files else np.zeros(0),
            json.loads(str(d["meta"])),
            exact,
        )

    @classmethod
    def from_tape(cls, path) -> RunLog:
        """A tape (host/tapes/tape.py, sp2.tape/1; a script recording: host/tapes/tapeout.py write_run) read back as the Run it was written from:
        the tick arrays, the frames, the HEALTH frames (none: Health.absent, as the header says), the runner's sent samples."""
        rec = _tape.read(str(path))
        ticks = rec.ticks

        def arr(key: str, width: int | None = None) -> np.ndarray:
            rows = [[np.nan if c is None else c for c in (x[key] if width else [x[key]])] for x in ticks]
            a = np.array(rows, float)
            return a if width else a[:, 0]

        frames = [e for e in rec.events if e.get("type") == "frame"]
        truth = [e["t_exp"] for e in frames]
        sent = [(e["t"], np.array(e["q"], float)) for e in rec.events if e.get("type") == "sent"]
        px = [None if e["px"] is None else _nan(e["px"]) for e in frames]
        pose = [None if e.get("pose") is None else _nan(e["pose"]) for e in frames]  # (a tape from before #423 has none)
        return cls(
            tick_t=arr("t"),
            sent=arr("sent", 6),
            setpoint=arr("setpoint", 6),
            stamp=arr("stamp", 6),
            theta=arr("theta"),
            read_q=arr("read_q", 6),
            frame_t=np.array([e["t_ready"] for e in frames], float),
            frame_px=px,
            health=_health_of(rec),
            frame_truth_t=np.array(truth, float) if frames and all(t is not None for t in truth) else np.zeros(0),
            meta={k: v for k, v in rec.header.items() if k != "kind"},
            exact=True,
            sent_log=sent or None,
            trim=_trim(rec.end),
            frame_pose=pose if any(p is not None for p in pose) else [],
            frame_simulated=bool(frames) and all(e.get("simulated") for e in frames),
        )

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

    def attach(self, host, machine: MachineView) -> Recorder:
        tick, frame = host.tick, host.frame
        self.machine = machine  # its health() is the run's HEALTH frames

        def tick_(t, status):
            q = tick(t, status)
            self.tick.append((t, np.array(q), host.setpoint.copy(), status.t.copy(), host.sync.theta, status.q.copy()))
            return q

        def frame_(f):
            marks = f.marks if isinstance(f, MarkFrame) else None
            if isinstance(f, MarkFrame) and f.ids is not None:  # the board: its seen corners at their ChArUco ids, NaN elsewhere (host/sense/marker.py)
                px = None if marks is None else pad(f.ids, marks)
            else:
                px = marks if marks is not None else (None if f.px is None else np.asarray(f.px)[None])
            self.frames.append((f.ready, px, f.t, None))
            return frame(f)

        host.tick, host.frame = tick_, frame_
        return self

    def frame_seen(self, ready: float, px: np.ndarray | None, t_exp: float, pose: np.ndarray | None) -> None:
        """A camera frame that did not come through the host's tick: the camera's own observation (REAL: camd's detection as the hub's vision
        stream judged it, host/served/realrecord.py; `px` the (N_IDS, 2) pixels at their ids, NaN unseen; `pose` the plate pose it gives, None:
        not placed). Kept in the same list the tick's frames are (one list, one run): its stream's thread appends, the tape's reader finds both."""
        self.frames.append((ready, px, t_exp, pose))

    def run(self, **meta) -> RunLog:
        t, sent, sp, st, th, rq = (np.array(c) for c in zip(*self.tick, strict=True))
        health = Health.of([x for x in self.machine.health() if t[0] <= x[0] <= t[-1]]) if self.machine.has_firmware else Health.absent()
        return RunLog(
            t,
            sent,
            sp,
            st,
            th,
            rq,
            np.array([f[0] for f in self.frames]),
            [f[1] for f in self.frames],
            health,
            frame_truth_t=np.array([f[2] for f in self.frames]),
            meta=meta,
            frame_pose=[f[3] for f in self.frames] if any(f[3] is not None for f in self.frames) else [],
        )


def _nan(rows) -> np.ndarray:
    """A tape's rows of numbers (a null is NaN: the tape keeps what the run had) as an array."""
    return np.array(
        [[np.nan if c is None else c for c in p] for p in rows] if rows and isinstance(rows[0], list) else [np.nan if c is None else c for c in rows], float
    )


def _health_of(rec) -> Health:
    """The tape's HEALTH events as Health (none: Health.absent, as the header says)."""
    health = [e for e in rec.events if e.get("type") == "health"]
    if not rec.header.get("health_present"):
        return Health.absent()
    t = np.array([e["t"] for e in health], float)
    core = {f: np.array([e["core"][f] for e in health], np.uint32) for f in FIELDS + BUS_FIELDS}
    leg = {f: np.array([e["leg"][f] for e in health], np.uint32).reshape(len(health), 6) for f in LEG_FIELDS}
    return Health(True, t, core, leg)


def _trim(end: dict | None) -> np.ndarray | None:
    """A tape end line's trim (crank rad; a null entry NaN), None when it kept none."""
    got = (end or {}).get("trim")
    return None if got is None else np.array([np.nan if c is None else c for c in got], float)
