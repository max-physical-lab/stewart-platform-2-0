"""What a run leaves for the estimators: the host's own records, the same on the simulated and the real machine.

`Recorder.attach(host)` taps a Host (host/session/host.py: both machines run it): per tick the host time, the crank angles
it sent, its setpoint, and the encoders' reads (each drive's G474 stamp and angle, and the clock fit's `theta` that
maps stamps to host time: host/clock/model.py); per camera frame the host time it arrived (`ready`: the host stamps a frame when it receives it) and the pixels (`px`, one row a marker or the
ball). A frame's exposure time is not known on the real machine (it is the latency being identified): the sim
adds it as `truth_t` for the tests only. Estimators read `Run`'s arrays, never the host. What a read is, how often and how fresh they come, and whether a drive
follows are Run's methods (host/link/reads.py holds the definitions once).
"""

from __future__ import annotations

import dataclasses
from array import array
from collections.abc import Sequence
from dataclasses import dataclass, field

import json
from pathlib import Path

import numpy as np

from core import durable
from host.link import reads as rd
from host.machine.machine import MachineView
from host.sense.marker import MarkFrame, pad
from host.tapes import tape as _tape
from host.tapes.columns import DET, Floats, Frames, det_columns, det_row


FIELDS = (
    "f5_deferred",
    "f5_clipped",
    "stray",
    "bad_crc",
    "tx_refused",
)  # the core's lifetime counters, one each per frame
LEG_FIELDS = (
    "asks",
    "misses",
    "skips",
    "slips",
    "giveups",
)  # each leg's, six each; giveups: the reader gave up on a read (lifetime)
BUS_FIELDS = (
    "tec0",
    "tec1",
    "rec0",
    "rec1",
)  # each CAN bus's FDCAN error counters (now, not lifetime: TEC 0-255, REC 0-127)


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
        core |= {
            f"{k}{b}": np.array([getattr(m, k)[b] for _, m in frames], np.uint32)
            for k in ("tec", "rec")
            for b in range(2)
        }
        leg = {f: np.array([getattr(m, f) for _, m in frames], np.uint32).reshape(len(frames), 6) for f in LEG_FIELDS}
        return cls(True, t, core, leg)

    @classmethod
    def absent(cls) -> Health:
        return cls(
            False,
            np.zeros(0),
            {f: np.zeros(0, np.uint32) for f in FIELDS + BUS_FIELDS},
            {f: np.zeros((0, 6), np.uint32) for f in LEG_FIELDS},
        )


@dataclass
class RunLog:
    tick_t: np.ndarray  # host s, per tick
    sent: np.ndarray  # (n, 6) crank rad sent
    setpoint: np.ndarray  # (n, 6) mm, deg: the host's pose setpoint
    stamp: (
        np.ndarray
    )  # (n, 6) G474 s each drive's last read was taken: what identifies a read (it moves only on a new one)
    theta: (
        np.ndarray
    )  # (n,) s: the clock fit's G474 time − host time at each tick (it moves every STATUS: not an identity)
    read_q: np.ndarray  # (n, 6) crank rad read (as the encoders say: the host's trim not applied)
    frame_t: np.ndarray  # host s each camera frame arrived
    frame_px: Sequence[
        np.ndarray | None
    ]  # per frame, pixels (k, 2) or None (not seen): a list, or the Recorder's columns (host/tapes/columns.py)
    health: Health  # the G474's HEALTH frames over the run (required: a run says what its machine reported, or that it has no firmware)
    frame_truth_t: np.ndarray = field(
        default_factory=lambda: np.zeros(0)
    )  # the exposure time (host s): the simulated camera's true one; REAL's, arrival − τ (meta.camera.tau_s)
    meta: dict = field(default_factory=dict)
    exact: bool = True  # False: a legacy file, which kept only `stamp − theta` (as `stamp`, theta 0): a read is a jump (rd.LEGACY_JUMP)
    sent_log: SentLog | None = (
        None  # the runner's (link s, crank angles) per tick, when the run had one (a tape's `sent` events)
    )
    trim: np.ndarray | None = (
        None  # (6,) crank rad: the host's trim at the run's end (a tape's `end`; None: none kept). The host's angles are read_q + trim
    )
    frame_pose: Sequence[np.ndarray | None] = field(
        default_factory=list
    )  # per frame, the plate pose (6, mm and deg, the host's frame) it carries: REAL's, the camera's own measurement (camd's
    # pixels through the judge); SIM's, the twin's at the exposure (host/served/simcam.py). None: none for that frame; empty list: none kept (#423)
    frame_simulated: bool = False  # the frames are the simulated machine's (their pixels and pose are the twin's, not a camera's): the tape's `simulated`
    frame_det: np.ndarray = field(
        default_factory=lambda: np.zeros((0, len(DET)))
    )  # per frame, what the detector said (columns.DET), NaN: not
    # (n,) ms per tick since the daemon received the command the plate was following (NaN: no pose stream followed); None: not kept
    aim_age_ms: np.ndarray | None = None

    def host_reads(self, leg: int) -> tuple[np.ndarray, np.ndarray]:
        """`reads` in the host's frame (read_q + trim: what the hub drives, judges and shows; host/session/host.py tick). The trim is the run's
        end one: a trim that moved during the run (vision Follow's increments, ≤ a few tenths of a degree) is not on the tape."""
        t, q = self.reads(leg)
        return t, q + (0.0 if self.trim is None else float(self.trim[leg]))

    def between(self, t0: float, t1: float) -> RunLog:
        """The run's ticks, camera frames and HEALTH frames with a host time in [t0, t1]; the rest as it is."""
        k = (self.tick_t >= t0) & (self.tick_t <= t1)
        f = np.flatnonzero((self.frame_t >= t0) & (self.frame_t <= t1))
        h = (self.health.t >= t0) & (self.health.t <= t1)
        health = dataclasses.replace(
            self.health,
            t=self.health.t[h],
            core={n: a[h] for n, a in self.health.core.items()},
            leg={n: a[h] for n, a in self.health.leg.items()},
        )
        ticks = {n: getattr(self, n)[k] for n in ("tick_t", "sent", "setpoint", "stamp", "theta", "read_q")}
        if self.aim_age_ms is not None:
            ticks["aim_age_ms"] = self.aim_age_ms[k]
        per_frame = {n: getattr(self, n)[f] for n in ("frame_t", "frame_truth_t", "frame_det") if len(getattr(self, n))}
        per_frame |= {n: [getattr(self, n)[i] for i in f] for n in ("frame_px", "frame_pose") if len(getattr(self, n))}
        return dataclasses.replace(self, health=health, **ticks, **per_frame)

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
                frame_det=self.frame_det,
                meta=json.dumps(self.meta),
                **({} if self.aim_age_ms is None else {"aim_age_ms": self.aim_age_ms}),
                h_present=self.health.present,
                h_t=self.health.t,
                **{f"h_{f}": v for f, v in self.health.core.items()},
                **{f"h_{f}": v for f, v in self.health.leg.items()},
            ),
        )

    @classmethod
    def load(cls, path) -> RunLog:
        d = np.load(Path(path))
        px = [
            None if np.isnan(p).all() else p for p in d["frame_px"]
        ]  # (the board's ids stay put: NaN is an unseen corner)
        exact = "stamp" in d.files
        stamp, theta = (d["stamp"], d["theta"]) if exact else (d["read_t"], np.zeros(len(d["tick_t"])))
        # (a file from before the bus counters or the giveups has no h_tec0 / h_giveups: it says it has none, not zeros)
        ok = "h_present" in d.files and "h_tec0" in d.files and "h_giveups" in d.files
        health = (
            Health(
                bool(d["h_present"]),
                d["h_t"],
                {f: d[f"h_{f}"] for f in FIELDS + BUS_FIELDS},
                {f: d[f"h_{f}"] for f in LEG_FIELDS},
            )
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
            frame_det=det_columns(d["frame_det"] if "frame_det" in d.files else np.zeros((0, len(DET)))),
            aim_age_ms=d["aim_age_ms"] if "aim_age_ms" in d.files else None,
        )

    def wire(self) -> RunLog:
        """This run with its per-frame lists packed (PackedList), for the trip to the run-files child: the hub pickles the arguments on its own
        thread. A run whose frames are columns (a Recorder's: `_Ragged`) is already two buffers per list: it is sent as it is."""
        return dataclasses.replace(
            self,
            frame_px=PackedList(self.frame_px) if isinstance(self.frame_px, list) else self.frame_px,
            frame_pose=(PackedList(self.frame_pose) if isinstance(self.frame_pose, list) else self.frame_pose)
            if self.frame_pose
            else [],
        )

    def unwire(self) -> RunLog:
        """The run `wire` packed, as it was (a run that was not packed is returned as it is)."""
        px = self.frame_px.unpack() if isinstance(self.frame_px, PackedList) else self.frame_px
        pose = self.frame_pose.unpack() if isinstance(self.frame_pose, PackedList) else self.frame_pose
        return dataclasses.replace(self, frame_px=px, frame_pose=pose)

    @classmethod
    def from_tape(cls, path, *, frames: bool = True) -> RunLog:
        """A tape (host/tapes/tape.py, sp2.tape/1; a script recording: host/tapes/tapeout.py write_run) read back as the Run it was written from:
        the tick arrays, the frames (`frames=False`: none kept), the HEALTH frames (none: Health.absent, as the header says), the runner's sent samples."""
        return cls.read_tape(path, frames=frames)[0]

    @classmethod
    def read_tape(cls, path, *, frames: bool = True) -> tuple[RunLog, _tape.TapeFile]:
        """`from_tape` and the tape it was read from, in one pass over the file: the tick and sent columns fill as the lines come (`_Columns`,
        `SentLog`: no dict per tick is kept, so a long run costs its arrays, not its objects). The tape's `ticks` is left empty and its `events`
        hold no `sent` (they are the run's `sent_log`); its header, end line and other events are whole."""
        cols, sent = _Columns(), SentLog()
        rec = _tape.read(str(path), frames=frames, on_tick=cols.add, on_sent=lambda e: sent.append((e["t"], e["q"])))
        run = cls(
            tick_t=cols.col("t"),
            sent=cols.wide("sent"),
            setpoint=cols.wide("setpoint"),
            stamp=cols.wide("stamp"),
            theta=cols.col("theta"),
            read_q=cols.wide("read_q"),
            health=_health_of(rec),
            meta={k: v for k, v in rec.header.items() if k != "kind"},
            exact=True,
            sent_log=sent or None,
            trim=_trim(rec.end),
            aim_age_ms=cols.aim_age_ms(),
            **_frame_fields([e for e in rec.events if e.get("type") == "frame"]),
        )
        return run, rec

    def reads(self, leg: int) -> tuple[np.ndarray, np.ndarray]:
        """(host s, rad) of leg's distinct reads: each once, at the host time its stamp maps to when it first came."""
        keep = rd.fresh(self.stamp[:, leg], self.tol)
        return self.read_t[keep, leg], self.read_q[keep, leg]

    def read_ages(self, ticks: np.ndarray | None = None) -> np.ndarray:
        """(n, 6) s: at each tick (all, or those `ticks` indexes) how old each drive's newest read was (`rd.ages`); NaN before its first read."""
        t = self.tick_t if ticks is None else self.tick_t[ticks]
        return np.column_stack([rd.ages(self.reads(leg)[0], t) for leg in range(self.stamp.shape[1])])

    def read_cranks(self, ticks: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(lag, follow), each (n, 6) crank deg, at the ticks `ticks` indexes: `lag`, how far the angle sent moved while the drive's newest read
        aged (|sent now − sent when it was read|); `follow`, how far that read stood from the angle sent when it was taken (the read's age taken out:
        the drive's own following error, the servo's delay included). NaN before a drive's first read."""
        age = self.read_ages(ticks)
        taken = (
            np.searchsorted(self.tick_t, self.tick_t[ticks][:, None] - age, side="right") - 1
        )  # the tick each newest read was taken at
        taken = np.clip(taken, 0, None)
        legs = np.arange(self.sent.shape[1])
        then = self.sent[taken, legs]
        lag = np.degrees(np.abs(self.sent[ticks] - then))
        follow = np.degrees(np.abs(self.read_q[ticks] - then))
        return np.where(np.isfinite(age), lag, np.nan), np.where(np.isfinite(age), follow, np.nan)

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


class PackedList:
    """A list of arrays (or None) as one flat buffer and the shapes: the form a save's run takes on its way to the run-files child
    (host/served/runfiles.py RunFiles). Pickled as a list it is an object per frame: 46 ms of the hub's GIL for a 120 s run's 15,000 camera frames; as this,
    two buffers and a list of shape tuples."""

    def __init__(self, items: list) -> None:
        arrs = [None if x is None else np.asarray(x) for x in items]
        self.mask = [x is not None for x in arrs]
        self.dtypes = [x.dtype.str for x in arrs if x is not None]
        self.shapes = [x.shape for x in arrs if x is not None]
        self.flat = np.concatenate([x.reshape(-1) for x in arrs if x is not None]) if any(self.mask) else np.zeros(0)

    def unpack(self) -> list:
        out, at, k = [], 0, 0
        for present in self.mask:
            if not present:
                out.append(None)
                continue
            shape = self.shapes[k]
            size = int(np.prod(shape, dtype=np.int64))
            out.append(self.flat[at : at + size].reshape(shape).astype(self.dtypes[k]))
            at += size
            k += 1
        return out


class SentLog:
    """The runner's sent samples of one recording (link s, crank angles sent, per tick), columnar: `append((t, q))` is the list it replaces
    (host/served/rtrun.py), so a save's `sent` pickles as two buffers, not 96,000 tuples."""

    def __init__(self) -> None:
        self.t, self.q = Floats(), Floats()

    def append(self, item) -> None:
        t, q = item
        self.t.add(t)
        self.q.add(q)

    def between(self, t0: float, t1: float) -> SentLog:
        out = SentLog()
        for t, q in self:
            if t0 <= t <= t1:
                out.append((t, q))
        return out

    def __len__(self) -> int:
        return len(self.t.a)

    def __iter__(self):
        return zip(*self.arrays(), strict=True)

    def arrays(self) -> tuple[np.ndarray, np.ndarray]:
        """(n,) link s and (n, 6) crank rad, copies."""
        return self.t.arr(), self.q.arr(6)


class Recorder:
    def __init__(self) -> None:
        self._t, self._theta, self._aim_age = Floats(), Floats(), Floats()  # per tick (record_tick)
        self._cols = {k: Floats() for k in ("sent", "setpoint", "stamp", "read_q")}  # per tick, six each (see run)
        self.frames = Frames()  # per camera frame: arrival, exposure, pixels, plate pose (host/tapes/columns.py)
        self.ball_head = False  # the host's own frames carried a ball (not the board's corners) in this run: the ball head is on (host/served/realrecord.py cam_tap)

    def ticks(self) -> int:
        return len(self._t.a)

    def spaced(self) -> bool:
        """Two ticks at distinct host times: the least a run's sample period (host/served/tape_export.py script_document: the median of the
        tick intervals) is taken from. Fewer, or all at one time: no period, so no document."""
        return bool(np.any(np.diff(self._t.arr()) > 0))

    def record_tick(self, t: float, theta: float, q, setpoint, stamp, read_q, aim_age_ms: float) -> None:
        """One tick: host s, the clock fit's theta, the crank angles sent, the setpoint, each drive's read time and angle, and the age of the command
        the plate was following (ms; NaN: no pose stream followed)."""
        self._t.add(t)
        self._theta.add(theta)
        self._aim_age.add(aim_age_ms)
        for k, v in zip(("sent", "setpoint", "stamp", "read_q"), (q, setpoint, stamp, read_q), strict=True):
            self._cols[k].add(v)

    def attach(self, host, machine: MachineView) -> Recorder:
        tick, frame = host.tick, host.frame
        self.machine = machine  # its health() is the run's HEALTH frames

        def tick_(t, status):
            q = tick(t, status)
            # (a Host ticked here sends its setpoint the tick it takes it: no pose stream is followed)
            self.record_tick(t, host.sync.theta, q, host.setpoint, status.t, status.q, float("nan"))
            return q

        def frame_(f):
            marks = f.marks if isinstance(f, MarkFrame) else None
            if (
                isinstance(f, MarkFrame) and f.ids is not None
            ):  # the board: its seen corners at their ChArUco ids, NaN elsewhere (host/sense/marker.py)
                px = None if marks is None else pad(f.ids, marks)
            else:
                px = marks if marks is not None else (None if f.px is None else np.asarray(f.px)[None])
                self.ball_head = self.ball_head or not isinstance(f, MarkFrame)
            self.frames.add(f.ready, px, f.t, None, det_row(f.d_px, f.conf, f.det))
            return frame(f)

        host.tick, host.frame = tick_, frame_
        return self

    def frame_seen(self, ready: float, px: np.ndarray | None, t_exp: float, pose: np.ndarray | None) -> None:
        """A camera frame that did not come through the host's tick: the camera's own observation (REAL: camd's detection as the hub's vision
        stream judged it, host/served/realrecord.py; `px` the (N_IDS, 2) pixels at their ids, NaN unseen; `pose` the plate pose it gives, None:
        not placed). Kept in the same list the tick's frames are (one list, one run): its stream's thread appends, the tape's reader finds both."""
        self.frames.add(ready, px, t_exp, pose)

    def run(self, **meta) -> RunLog:
        t = self._t.arr()
        health = (  # an untimed HEALTH (None: before the machine's first telemetry, host/rtclient/machine.py) belongs to no run's window
            Health.of([x for x in self.machine.health() if x[0] is not None and t[0] <= x[0] <= t[-1]])
            if self.machine.has_firmware
            else Health.absent()
        )
        px, pose = self.frames.view()
        return RunLog(
            t,
            self._cols["sent"].arr(6),
            self._cols["setpoint"].arr(6),
            self._cols["stamp"].arr(6),
            self._theta.arr(),
            self._cols["read_q"].arr(6),
            self.frames.ready.arr(),
            px,
            health,
            frame_truth_t=self.frames.exp.arr(),
            meta=meta,
            frame_pose=pose if self.frames.has_pose() else [],
            frame_det=self.frames.det.arr(len(DET)),
            aim_age_ms=self._aim_age.arr(),
        )


class _Columns:
    """A tape's tick lines as flat float columns, filled as the lines come (`add` is the tape reader's `on_tick`): 8 bytes a number in an
    `array`, where a dict per tick held ~1.5 KB; a null (a NaN the tape kept as null) is NaN."""

    WIDE = ("sent", "setpoint", "stamp", "read_q")  # the six-vector fields of a tick line

    def __init__(self) -> None:
        self.t, self.theta = array("d"), array("d")
        self.vec = {k: array("d") for k in self.WIDE}
        self.age, self.aged = array("d"), False  # (`aged`: a tick line had the field)

    def add(self, x: dict) -> None:
        self.t.append(_num(x["t"]))
        self.theta.append(_num(x["theta"]))
        self.aged = self.aged or "aim_age_ms" in x
        self.age.append(_num(x.get("aim_age_ms")))
        for k, a in self.vec.items():
            a.extend(_num(c) for c in x[k])

    def col(self, key: str) -> np.ndarray:
        return np.array(getattr(self, key), float)

    def wide(self, key: str) -> np.ndarray:
        return np.array(self.vec[key], float).reshape(-1, 6)

    def aim_age_ms(self) -> np.ndarray | None:
        """RunLog.aim_age_ms; None: a tape from before the field."""
        return np.array(self.age, float) if self.aged else None


def _frame_fields(frame_events: list[dict]) -> dict:
    """The camera frames of a read tape as RunLog's fields: arrival, exposure, pixels, pose (none kept: an empty list), simulated."""
    truth = [e["t_exp"] for e in frame_events]
    pose = [
        None if e.get("pose") is None else _nan(e["pose"]) for e in frame_events
    ]  # (a tape from before #423 has none)
    return {
        "frame_t": np.array([e["t_ready"] for e in frame_events], float),
        "frame_px": [None if e["px"] is None else _nan(e["px"]) for e in frame_events],
        "frame_truth_t": np.array(truth, float) if frame_events and all(t is not None for t in truth) else np.zeros(0),
        "frame_pose": pose if any(p is not None for p in pose) else [],
        "frame_simulated": bool(frame_events) and all(e.get("simulated") for e in frame_events),
        "frame_det": np.array([det_row(e.get("d_px"), e.get("conf"), e) for e in frame_events], float).reshape(
            -1, len(DET)
        ),
    }


def _num(c) -> float:
    return float("nan") if c is None else c


def _nan(rows) -> np.ndarray:
    """A tape's rows of numbers (a null is NaN: the tape keeps what the run had) as an array."""
    return np.array(
        [[np.nan if c is None else c for c in p] for p in rows]
        if rows and isinstance(rows[0], list)
        else [np.nan if c is None else c for c in rows],
        float,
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
