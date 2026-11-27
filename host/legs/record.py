"""The run file: one JSON line per record, unrounded.

    {"kind": "header", ...}   what was asked and the machine's identity (fw, cfg, zero, turns); a traj run also carries `cmd_sha1`
    {"kind": "tick", ...}     every control tick: t (link s), prog, theta_cmd, theta_read, c_deg, r_deg, state, drives, fault, g474_t
    {"kind": "end", ...}      how the run ended (done | aborted + why)
    {"kind": "stat", ...}     runstat.stat of the ticks, appended after the run (a thread: it may come a moment after `end`)

`RunWriter` writes it; `read` loads it (a `.gz` too); `command` is the executed path (theta_cmd over prog, resampled at DT: the input a
replay feeds to any machine) and `command_hash` its identity. A traj run's header carries the hash of the trajectory it was given, so a
replay of a recorded run has the same hash as the run it replays, exactly (not up to the interpolation of its own ticks): the replay
labels its traj with the hash of the run it replays (`cmd_sha1` in the start request)."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import queue
import threading
from dataclasses import dataclass, field

import numpy as np

from . import runstat

DT = 0.005  # s: the sampling of a replayed command (prog axis)


QUEUE = 8192  # lines: about 40 s of 200 Hz ticks in hand before a line is dropped (the drop is counted, never silent)


class RunWriter:
    """One run's file. The control tick only queues lines (`line`, `close`); a writer thread serializes and writes them, so the
    tick never waits on the disk. A full queue drops the line and counts it; the end line carries the count as `dropped`.
    The file is opened here (synchronously: a run must not start if its file cannot be made) and flushed after every line."""

    def __init__(self, path: str):
        self.path = path
        self._fh = open(path, "x")  # noqa: SIM115 — closed by the writer thread
        self.dropped = 0
        self.error = ""  # a write that failed: the rest of the lines are dropped (and counted)
        self._q: queue.Queue = queue.Queue(maxsize=QUEUE)
        self._closing = threading.Event()
        self._final: tuple[str, dict] = ("end", {})
        self._thread = threading.Thread(target=self._write, name="run-writer", daemon=True)
        self._thread.start()

    @classmethod
    def create(cls, directory: str, stamp: str) -> RunWriter:
        """`run-<stamp>.jsonl` in `directory`; a second run in the same second gets `-2`, `-3`... (never overwrites a record)."""
        for n in range(1, 1000):
            path = os.path.join(directory, f"run-{stamp}.jsonl" if n == 1 else f"run-{stamp}-{n}.jsonl")
            try:
                return cls(path)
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

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the writer thread to finish (after `close`); True if it has."""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _emit(self, kind: str, fields: dict) -> None:
        if self.error:  # after a failed write the lines are not written (the thread goes on consuming so the tick never waits)
            return
        try:
            self._fh.write(json.dumps({"kind": kind, **fields}) + "\n")
            self._fh.flush()
        except Exception as e:
            self.error = repr(e)

    def _write(self) -> None:
        try:
            while True:
                try:
                    kind, fields = self._q.get(timeout=0.1)
                except queue.Empty:
                    if self._closing.is_set():  # the producer is done (it sets this after its last line): nothing is left
                        break
                    continue
                self._emit(kind, fields)
            kind, fields = self._final
            self._emit(kind, {**fields, "dropped": self.dropped, **({"write_error": self.error} if self.error else {})})
        finally:
            self._fh.close()


def append_stat(path: str, res: dict) -> None:
    with open(path, "a") as f:
        f.write(json.dumps({"kind": "stat", **res}) + "\n")


@dataclass
class Recording:
    path: str
    header: dict = field(default_factory=dict)
    ticks: list[dict] = field(default_factory=list)
    end: dict | None = None
    stat: dict | None = None  # the stat line, if the run has one


def read(path: str) -> Recording:
    rec = Recording(path)
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt") as f:
        for ln in f:
            if not ln.strip():
                continue
            d = json.loads(ln)
            kind = d.get("kind")
            if kind == "tick":
                rec.ticks.append(d)
            elif kind == "header":
                rec.header = d
            elif kind == "end":
                rec.end = d
            elif kind == "stat":
                rec.stat = {k: v for k, v in d.items() if k != "kind"}
    return rec


def stat_of(rec: Recording) -> dict:
    """runstat of the ticks that carried a command (what the engine computes at the end of a run)."""
    T = [x for x in rec.ticks if x.get("theta_cmd")]
    return runstat.stat([x["t"] for x in T], [x["theta_cmd"] for x in T], [x["theta_read"] for x in T])


def command(rec: Recording, dt: float = DT) -> np.ndarray:
    """The executed path: theta_cmd (deg, N x 6) of the 'running' ticks over prog, resampled every `dt` of prog."""
    T = [x for x in rec.ticks if x["phase"] == "running" and x.get("theta_cmd")]
    if len(T) < 2:
        raise ValueError(f"{rec.path}: no running ticks with a command")
    pr, th = np.array([x["prog"] for x in T]), np.array([x["theta_cmd"] for x in T])
    u = np.arange(0, pr[-1], dt)
    return np.stack([np.interp(u, pr, th[:, i]) for i in range(6)], 1)


def command_hash(traj, dt: float = DT) -> str:
    """sha1 of a trajectory (deg, N x 6) at the DT grid (as given when its dt is DT, else resampled), to 1e-6 deg."""
    a = np.asarray(traj, float)
    if abs(dt - DT) > 1e-12:
        u = np.arange(0.0, (len(a) - 1) * dt + 1e-12, DT)
        a = np.stack([np.interp(u, np.arange(len(a)) * dt, a[:, i]) for i in range(a.shape[1])], 1)
    return hashlib.sha1(np.round(a * 1e6).astype("<i8").tobytes()).hexdigest()


def recording_hash(rec: Recording) -> str:
    """The identity of what the run was told to do: its header's `cmd_sha1` (a traj run), else the hash of its executed path."""
    return rec.header.get("cmd_sha1") or command_hash(command(rec))
