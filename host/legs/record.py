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
from dataclasses import dataclass, field

import numpy as np

from . import runstat

DT = 0.005  # s: the sampling of a replayed command (prog axis)


class RunWriter:
    """One run's file, line-buffered: a crash loses at most the line being written."""

    def __init__(self, path: str):
        self.path = path
        self._fh = open(path, "x", buffering=1)  # noqa: SIM115 — closed by close()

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
        self._fh.write(json.dumps({"kind": kind, **fields}) + "\n")

    def close(self) -> None:
        if not self._fh.closed:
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
