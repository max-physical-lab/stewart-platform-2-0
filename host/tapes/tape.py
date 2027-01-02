"""The run tape, `sp2.tape/1`: the one format a recorded run is written in, read back and replayed from.

Lines (MCAP, host/tapes/mcaptape.py; JSON lines in files from before #1046): a `header` (what was asked, and the identity of what did it: one builder, `header`, for every writer), `tick` lines (one per
control tick, unrounded), `event` lines, an `end` (how it ended, its drop count), and a `stat` line after it (tapestat).
A tape/0 file (the first legs runs: no `schema` key) reads as LEGACY, its gaps filled in `_tape0`. The replay labels its traj with the
hash of the run it replays (`cmd_sha1`, `replay_of`); `command_hash` is the hash of the executed path. No simulator is imported here."""

from __future__ import annotations

import hashlib
import json
import re
import socket
from collections.abc import Callable
from functools import cache

from hwc.ops import endpoints
from hwc.tape import reader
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


TapeFile = reader.TapeFile


def header_of(path: str) -> dict:
    """The tape's header line alone ({} if there is none): a reader that needs only what the run is, not its samples."""
    return reader.header_of(lineio.lines(path))


def read(
    path: str,
    *,
    frames: bool = True,
    on_tick: Callable[[dict], None] | None = None,
    on_sent: Callable[[dict], None] | None = None,
) -> TapeFile:
    """The whole tape (hwc.tape.reader.read), a tape/0 file read as the current format (`_tape0`)."""
    rec = reader.read(
        path, lineio.lines(path), schema=SCHEMA, legacy=LEGACY, frames=frames, on_tick=on_tick, on_sent=on_sent
    )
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
