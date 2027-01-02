"""The run tape, `sp2.tape/1`: the one format a recorded run is written in, read back and replayed from.

Lines (MCAP, host/tapes/mcaptape.py; JSON lines in files from before #1046): a `header` (what was asked, and the identity of what did it: one builder, `header`, for every writer), `tick` lines (one per
control tick, unrounded), `event` lines, an `end` (how it ended, its drop count), and a `stat` line after it (tapestat).
A tape/0 file (the first legs runs: no `schema` key) reads as LEGACY, its gaps filled in `_tape0`. The replay labels its traj with the
hash of the run it replays (`cmd_sha1`, `replay_of`); `command_hash` is the hash of the executed path. No simulator is imported here."""

from __future__ import annotations

import logging
import hashlib
import json
import math
import os
import queue
import re
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from typing import IO, cast

from hwc.ops import endpoints, jsonlog
import numpy as np

from core import paths
from core.rig import rig_bytes
from host.cal import calstore
from source import provenance as code
from host.rules import robotjson
from host.tapes import lineio

SCHEMA, LEGACY = "sp2.tape/1", "sp2.tape/0"
# the header's provenance keys: the one list. A document echoes them in its meta (tape_export, realrecord) and a legs document in its header
# echo; a key added here must be in every header (tests/test_provenance_keys.py pins it).
PROVENANCE_KEYS = ("machine", "fw", "cfg", "git", "calibration_sha")
REPLAY_DT = 0.005  # s: the sampling of a replayed command (prog axis)
QUEUE = 8192  # lines: about 40 s of 200 Hz ticks in hand before a line is dropped (the drop is counted, never silent)
CHUNK = 32 * 1024  # bytes of lines in one MCAP chunk: what a kill can lose (about 0.15 s of a REAL run's lines)
STAT_WAIT = 30.0  # s the file stays open after its end line for the run's stat (`join` gives it); then it is finished without one


class _Sink:
    """The MCAP writer's file: whatever the RunWriter's `fh` is at the time (a test swaps it for a failing one)."""

    def __init__(self, w: RunWriter):
        self.w = w

    def write(self, data: bytes) -> int:
        return self.w.fh.write(data)

    def flush(self) -> None:
        self.w.fh.flush()

    def tell(self) -> int:
        return self.w.fh.tell()


class RunWriter:
    """One tape's file, written as a stream (MCAP, mcaptape.Stream): created exclusively at start (`open(path, "xb")`: a taken name is
    refused before the run begins), the lines handed to the file by a writer thread, a CHUNK at a time, so a crash keeps every chunk
    written before it (the tape is the raw record: "keep all raw data"). The control tick only queues lines (`line`, `close`) and never
    waits on the disk; a full queue drops the line and counts it. A write that fails is recorded in `error` and passed to `on_error`
    (ScriptRun's run state): the rest of the lines are dropped and counted, and the end line is still tried, carrying `write_error`.
    `join(stat=...)` puts the run's stat after the end line, finishes the file and returns the error."""

    def __init__(self, path: str, on_error: Callable[[str], None] | None = None):
        from host.tapes import mcaptape  # lazy: the first run loads the mcap package, not the hub's start

        self.path = path
        self._fh = open(path, "xb")  # FileExistsError: a taken name is refused here, before the run starts
        self.dropped = 0
        self.error = ""  # the first write that failed (repr); "" while the file is whole
        self._on_error = on_error
        self._q: queue.Queue = queue.Queue(maxsize=QUEUE)
        self._closing = threading.Event()
        self._final: tuple[str, dict] = ("end", {})
        self._stat: dict | None = None
        self._stat_given = threading.Event()
        self._thread = threading.Thread(target=self._write, name="run-writer", daemon=True)
        try:
            self._stream = mcaptape.Stream(
                cast(IO[bytes], _Sink(self)), CHUNK
            )  # (a file-like; the writer uses write, flush, tell)
            self._thread.start()
        except BaseException:  # a run that never started leaves no record: the empty file is ours
            self._fh.close()
            os.unlink(path)
            raise

    @classmethod
    def create(cls, directory: str, stamp: str, on_error: Callable[[str], None] | None = None) -> RunWriter:
        """`run-<stamp>.mcap` in `directory`; a second run in the same second gets `-2`, `-3`... (never overwrites a record)."""
        for n in range(1, 1000):
            path = os.path.join(directory, f"run-{stamp}.mcap" if n == 1 else f"run-{stamp}-{n}.mcap")
            try:
                return cls(path, on_error)
            except FileExistsError:
                continue
        raise FileExistsError(f"no free run file name for {stamp} in {directory}")

    def line(self, kind: str, **fields) -> None:
        """Queue one line (never blocks: a full queue drops it and counts it). Only the tick thread calls this, before `close`."""
        try:
            self._q.put_nowait((kind, fields))
        except queue.Full:
            self.dropped += 1

    def close(self, kind: str = "end", **fields) -> None:
        """Queue the file's last line (`kind` + `fields` + `dropped`) and let the writer finish. Returns at once; `join` waits."""
        self._final = (kind, fields)
        self._closing.set()

    def join(self, timeout: float | None = None, stat: dict | None = None) -> str:
        """Finish the file (after `close`): `stat` (tapestat's, when given) is its last line. Returns the write error ('' when every line
        is on the file); 'still writing' when the writer has not finished by the timeout."""
        if not self._stat_given.is_set():
            self._stat = stat
            self._stat_given.set()
        self._thread.join(timeout)
        return self.error if self.done else "still writing"

    @property
    def done(self) -> bool:
        return not self._thread.is_alive()

    def _fail(self, err: str) -> None:
        if self.error:
            return
        self.error = err
        if self._on_error is not None:
            try:
                self._on_error(err)
            except Exception as e:  # noqa: BLE001 a callback never stops the writer
                jsonlog.event(
                    logging.getLogger(__name__),
                    logging.ERROR,
                    "on_error_failed",
                    f"run writer: on_error failed ({type(e).__name__}: {e}); the first write error is {err!r}",
                )

    @property
    def fh(self):
        """Underlying output stream owned by the `run-writer` thread."""
        return self._fh

    @fh.setter
    def fh(self, value) -> None:
        """Replace the output stream; only safe before any lines are queued onto `run-writer` (fault-injection hook)."""
        self._fh = value

    def emit(self, kind: str, fields: dict, *, final: bool = False) -> None:
        if (
            self.error and not final
        ):  # after a failed write the lines are dropped and counted; the end line is still tried
            self.dropped += 1
            return
        try:
            self._stream.add({"kind": kind, **fields})
        except Exception as e:  # noqa: BLE001 recorded in `error` (the first failure)
            self._fail(repr(e))

    def _write(self) -> None:
        try:
            while True:
                # read before the get: a True here means every line the producer queued is already in the queue, so an empty get
                # that follows is the true end (a flag read after an empty get could be set by a line queued just before it)
                closing = self._closing.is_set()
                try:
                    kind, fields = self._q.get(timeout=0.1)
                except queue.Empty:
                    if closing:
                        break
                    continue
                self.emit(kind, fields)
            kind, fields = self._final
            self.emit(
                kind,
                {**fields, "dropped": self.dropped, **({"write_error": self.error} if self.error else {})},
                final=True,
            )
            self._stat_given.wait(STAT_WAIT)
            if self._stat is not None:
                self.emit("stat", self._stat, final=True)
            try:
                self._stream.finish()
            except Exception as e:  # noqa: BLE001 recorded in `error` (the first failure)
                self._fail(repr(e))
        finally:
            try:
                self._fh.close()
            except Exception as e:  # noqa: BLE001 recorded in `error` (the first failure)
                self._fail(repr(e))


@dataclass
class TapeFile:
    path: str
    header: dict = field(default_factory=dict)
    ticks: list[dict] = field(default_factory=list)
    end: dict | None = None
    stat: dict | None = None  # the stat line, if the run has one
    events: list[dict] = field(default_factory=list)  # `event` lines (frame, health)
    schema: str = LEGACY  # what the file says it is (LEGACY: it says nothing, a tape/0 file, read through `_tape0`)


def header_of(path: str) -> dict:
    """The tape's header line alone (the first line that is one; {} if there is none): a reader that needs only what the run is, not its samples."""
    for d in lineio.lines(path):
        if d.get("kind") == "header":
            return d
    return {}


def _finite_time(path: str, i: int, tick: dict) -> None:
    """A tick's time is a finite number, or the file is refused: a clock fault writes it as null (NaN once read), and a reader that takes it
    as an abscissa places the tick nowhere and misclassifies the run with no error (#1382). Refused here, in tape.read: the one reader of
    tick lines that takes `t`."""
    if "t" not in tick:  # no `t` at all (a wall-clock tick): this check is for a time that is present
        return
    t = tick["t"]
    if isinstance(t, bool) or not isinstance(t, int | float) or not math.isfinite(t):
        raise ValueError(
            f"{path}: tick {i} has no finite time (t={t!r}): the tick clock gave no reading while it was recorded, so the file cannot be "
            "analysed; re-record the run with a readable clock"
        )


def _schema(path: str, header: dict) -> str:
    """What the header says the file is, LEGACY when it says nothing. A newer format is refused by name, never read as if it were today's."""
    schema = header.get("schema", LEGACY)
    if schema not in (SCHEMA, LEGACY):
        raise ValueError(f"{path}: schema {schema!r}: this version reads {SCHEMA!r}")
    return schema


def read(
    path: str,
    *,
    frames: bool = True,
    on_tick: Callable[[dict], None] | None = None,
    on_sent: Callable[[dict], None] | None = None,
) -> TapeFile:
    """The whole tape. `on_tick`, when given, takes each tick line as it is read and the tick is not kept in `ticks` (a reader that builds
    its own arrays holds no dict per tick: host/tapes/runlog.py RunLog.read_tape). `frames=False` keeps no frame event (a camera frame's pixel
    lists are most of a long run's objects; a reader that does not need them skips them). `on_sent`, when given, takes each `sent` event (one a
    tick) the way `on_tick` takes the ticks: it is not kept in `events`. A tick whose time is not a finite number raises ValueError (#1382), and so
    does a schema this version does not know (`_schema`)."""
    rec = TapeFile(path)
    n_ticks = 0
    for d in lineio.lines(path):
        kind = d.get("kind")
        if kind == "tick":
            _finite_time(path, n_ticks, d)
            n_ticks += 1
            if on_tick is None:
                rec.ticks.append(d)
            else:
                on_tick(d)
        elif kind == "header":
            rec.header = d
            rec.schema = _schema(path, d)
        elif kind == "end":
            rec.end = d
        elif kind == "stat":
            rec.stat = {k: v for k, v in d.items() if k != "kind"}
        elif kind == "event":
            what = d.get("type")
            if what == "sent" and on_sent is not None:
                on_sent(d)
            elif frames or what != "frame":
                rec.events.append(d)
    if rec.schema == LEGACY:
        _tape0(rec)
    return rec


def _tape0(rec: TapeFile) -> None:
    """A tape/0 file (no `schema`) read as the current format: `mode` from the shape's text when absent; a scalar `to` is one angle for
    all six legs (the run computed it by numpy broadcasting); `dropped` is unknown (None) where the end line lacks it."""
    h = rec.header
    if "mode" not in h:
        shape = str(h.get("shape", ""))
        h["mode"] = "traj" if "sampled" in shape else "roundtrip" if "2 pi" in shape else "arrive"
    if "to" in h and not isinstance(h["to"], list):
        h["to"] = [float(h["to"])] * 6
    if rec.end is not None:
        rec.end.setdefault("dropped", None)


def command_hash(traj, dt: float = REPLAY_DT) -> str:
    """sha1 of a trajectory (deg, N x 6) at the REPLAY_DT grid (as given when its dt is REPLAY_DT, else resampled), to 1e-6 deg."""
    a = np.asarray(traj, float)
    if abs(dt - REPLAY_DT) > 1e-12:
        u = np.arange(0.0, (len(a) - 1) * dt + 1e-12, REPLAY_DT)
        a = np.stack([np.interp(u, np.arange(len(a)) * dt, a[:, i]) for i in range(a.shape[1])], 1)
    return hashlib.sha1(np.round(a * 1e6).astype("<i8").tobytes()).hexdigest()


# ---- the header: one builder, the provenance every tape carries ----


def _role() -> str | None:
    """The host this process runs on: the deploy table's host whose address is bound here (felix, oscar), else None."""
    for name, h in paths.endpoints()["hosts"].items():
        try:
            with socket.socket() as s:
                s.bind((endpoints.host_ip(h), 0))
            return name
        except (OSError, ValueError):  # (ValueError: a host with no known address)
            continue
    return None


@cache
def static_provenance() -> dict:
    """What a process does not change: the code (git describe), the host, the rig's identity, the crank length (cad/hardware.json).
    Read once: the control thread never runs a subprocess (Engine.__init__ calls this)."""

    try:
        raw = rig_bytes()
    except FileNotFoundError:  # a tree never built: the header says so (None), it does not fail
        raw = None
    hw = json.loads(paths.hardware_json().read_text())
    return {
        "git": code.commit(),
        "host_role": _role(),
        "rig_sha": hashlib.sha256(raw).hexdigest() if raw else None,
        "robot_hash": robotjson.robot_hash(json.loads(raw)) if raw else None,
        "crank_mm": hw["crank_len"],
    }


def log_identity() -> dict:
    """What a link log is a run of, as its `session` event says it (host/served/realsession.py): the code and the rig by sha, the one
    its readings were made with (#1048). The same values a tape's header carries (static_provenance)."""
    p = static_provenance()
    return {"git": p["git"], "rig_sha": p["rig_sha"]}


def calibration_identity() -> dict:
    """The calibration file's sha256 as the host loads it (None when there is no file)."""
    return {"calibration_sha": calstore.sha()}


def sha1_label(v: object) -> bool:
    """A run's identity label (`cmd_sha1`, `replay_of`): 40 lowercase hex digits, a sha1 (command_hash, identity)."""
    return isinstance(v, str) and _SHA1_LABEL.fullmatch(v) is not None


_SHA1_LABEL = re.compile("[0-9a-f]{40}")


def provenance(
    *,
    machine: str,
    scale: float | None,
    hz: float | None,
    fw=None,
    cfg=None,
    rig: str | None = None,
    calibration_sha: str | None = None,
) -> dict:
    """The flat provenance keys of a header: the static part, the calibration's, and what this run ran on (`rig`: the served rig, from the caller).
    `calibration_sha` is the calibration the run used, as read when it armed (a run's calibration is the one it started with, not the
    file's at write time); None reads the file now, for a caller that arms nothing."""
    cal = calibration_identity()["calibration_sha"] if calibration_sha is None else calibration_sha
    return {
        **static_provenance(),
        "calibration_sha": cal,
        "machine": machine,
        "scale": scale,
        "hz": hz,
        "fw": fw,
        "cfg": cfg,
        "rig": rig,
    }


def header(
    run_kind: str,
    *,
    channels: dict,
    machine: str,
    scale: float | None,
    hz: float | None,
    fw=None,
    cfg=None,
    rig: str | None = None,
    calibration_sha: str | None = None,
    **fields,
) -> dict:
    """The first line of a tape (the writer adds its `kind`): the schema, the run's kind and channels, the provenance, the caller's fields
    (a script recording's `meta`: the run's own meta, see run_meta)."""
    return {
        "schema": SCHEMA,
        "run_kind": run_kind,
        "channels": channels,
        **provenance(machine=machine, scale=scale, hz=hz, fw=fw, cfg=cfg, rig=rig, calibration_sha=calibration_sha),
        **fields,
    }


RUN_KEYS_BEFORE_META = (
    "script",
    "params",
    "script_t0",
)  # what a script tape written before the header's `meta` kept at the top level


def run_meta(header: dict) -> dict:
    """A script tape's run meta: what its recording made, apart from the provenance (the header's top-level keys) and the end line's
    (`ended`, `loop`). Tapes with a `meta` key carry it there; a tape written before has its run keys at the top level. The pre-meta
    form is pinned by tests/test_tape_export.py (its export's meta, and an empty sender's sent_mismatch)."""
    if "meta" in header:
        return dict(header["meta"])
    return {k: header[k] for k in RUN_KEYS_BEFORE_META if k in header}
