"""A recorded run as one bundle: its tape (`<tapes>/<name>.tape.mcap`, the record; a `.tape.jsonl.gz` from before MCAP is read as it is), its replay document (`<runs>/<name>.json`, derived from the tape:
host/served/tape_export.py) and its manifest (a small JSON beside the tape, named `<name>.manifest` plus the JSON suffix, a few hundred bytes: what the run is, so a list never opens a tape).

`write_manifest` is called by tape_export.export (every tape that becomes a document gets one, whoever exported it); `listing` is the runs' catalogue
(a run recorded before the manifest is listed from what its files say, `legacy`); `trash` moves a bundle out of the runs (`<state>/trash/<stamp>-<name>/`:
a raw record is never deleted by a button; nothing empties the trash: it is the operator's folder). Light imports only: the served machine's process loads this without the simulator."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from core import durable, paths
from host.base import tracking
from host.tapes import tapename

SCHEMA = "sp2.bundle/1"


def tape_file(name: str, directory: Path | None = None) -> Path:
    """The recording's tape: the MCAP file; the gzip one a recording from before MCAP left, where only that is there."""
    d = paths.tapes_dir() if directory is None else directory
    new, old = d / f"{name}{tapename.SUFFIX}", d / f"{name}{tapename.OLD_SUFFIX}"
    return old if old.exists() and not new.exists() else new


def doc_file(name: str) -> Path:
    return paths.runs_dir() / f"{name}.json"


def manifest_file(name: str) -> Path:
    return paths.tapes_dir() / f"{name}.manifest.json"


def trash_dir() -> Path:
    return paths.state_dir() / "trash"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


PINS = (
    "git",
    "fw",
    "cfg",
    "calibration_sha",
    "rig_sha",
    "robot_hash",
    "machine",
)  # what a run is a run of, as its tape's header says


def write_manifest(
    tape: Path, doc_path: Path, doc: dict, end: dict | None, into: Path | None = None, header: dict | None = None
) -> Path:
    """The manifest of the bundle whose tape is `tape` and whose document `doc` was written to `doc_path`; written whole or not at all
    (a temporary file renamed). `end`: the tape's end line (None: a tape/0 file). `into`: the folder to write it in (default: beside the tape, where
    the catalogue reads it; an offline reader of someone else's tapes names its own, so it writes nothing there)."""
    meta = doc.get("meta") or {}
    t = doc.get("t") or [0.0]
    m = {
        "schema": SCHEMA,
        "name": doc["name"],
        "pins": {k: (header or {}).get(k) for k in PINS},  # (with `who`: the index a run is found by, #1005)
        "who": ((header or {}).get("meta") or {}).get("who"),
        "label": doc.get("label", doc["name"]),
        "kind": meta.get("kind"),
        "machine": meta.get("machine"),
        "ended": meta.get("ended"),
        "duration_s": t[-1],
        "samples": len(t),
        "ticks": (end or {}).get("ticks"),
        "events": len(meta.get("events") or ()),
        "tracking": meta.get(
            "tracking"
        ),  # how far the plate was from its setpoint over the script (host/base/tracking.py), else null
        "ball": tracking.kept_ball(
            (meta.get("ball") or {}).get("score")
        ),  # a Balance trial's verdict (host/base/tracking.py ball_score), else null
        "routine": meta.get(
            "routine"
        ),  # {name, id} of the saved routine this run played (host/served/routinerun.py), else null
        "amp": meta.get(
            "amp"
        ),  # a run recorded before a routine lost its `amp` (12-07) says its dry-run multiplier here, else null
        "tape": {"file": tape.name, "bytes": tape.stat().st_size, "sha256": _sha256(tape)},
        "doc": {"file": doc_path.name, "bytes": doc_path.stat().st_size},
    }
    out = (tape.parent if into is None else into) / f"{doc['name']}.manifest.json"
    part = out.with_name(out.name + f".{os.getpid()}.part")
    try:
        part.write_text(json.dumps(m))
        durable.replace_path(part, out)
    finally:
        part.unlink(missing_ok=True)
    return out


def manifest_fields(doc: Path) -> dict | None:
    """The manifest of the run document `doc` (<runs>/<name>.json; its manifest is `manifest_file(doc.stem)`), or None. The manifest is written
    after its document (tape_export.export), so one whose `doc.bytes` is not the document's size is an earlier export's and is not used: the
    catalogue and the replay list then read what the document says."""
    try:
        m = json.loads(manifest_file(doc.stem).read_text())
        size = doc.stat().st_size
    except (OSError, ValueError):
        return None
    if (
        not isinstance(m, dict)
        or m.get("schema") != SCHEMA
        or not isinstance(m.get("doc"), dict)
        or m["doc"].get("bytes") != size
    ):
        return None
    return {**m, "ball": tracking.kept_ball(m["ball"])} if "ball" in m else m


def _entry(doc: Path) -> dict | None:
    """One bundle's catalogue line: the manifest's, or (a run recorded before it) what its files say. None: the run left while it was read."""
    name = doc.stem
    try:
        at, size = doc.stat().st_mtime, doc.stat().st_size
    except FileNotFoundError:
        return None
    m = manifest_fields(doc)
    if m is not None:
        return {**m, "at": at, "tape_present": tape_file(name).exists()}
    return {
        "name": name,
        "label": name,
        "kind": None,
        "machine": None,
        "ended": None,
        "duration_s": None,
        "samples": None,
        "legacy": True,
        "at": at,
        "tape_present": tape_file(name).exists(),
        "doc": {"file": doc.name, "bytes": size},
    }


def listing() -> list[dict]:
    """Every run of the runs folder, newest first (the replay page's own list is hwc's index of the folder: this one says more)."""
    d = paths.runs_dir()
    docs = [f for f in d.glob("*.json") if f.name != "index.json"] if d.is_dir() else []
    return sorted((e for f in docs if (e := _entry(f)) is not None), key=lambda e: e["at"], reverse=True)


def trash(name: str) -> list[str]:
    """Move the bundle `name` (its tape, manifest and document) into a folder of the trash and return the names moved; FileNotFoundError when there is
    no such run. The tape (the record) goes first and the document last, each by an atomic rename (the folders are one volume: a move that cannot be
    one raises and puts back what it moved): a run is never half in the catalogue, and nothing is unlinked."""
    if not paths.RECORD_NAME.fullmatch(name) or not doc_file(name).is_file():
        raise FileNotFoundError(f"run {name!r}: there is no such recording")
    m = manifest_fields(doc_file(name))
    tape = (
        paths.tapes_dir() / m["tape"]["file"] if m is not None else tape_file(name)
    )  # (a tape exported under another stem is still the bundle's)
    parts = [f for f in (tape, manifest_file(name), doc_file(name)) if f.exists()]
    dest = durable.free_name(trash_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}")
    durable.move_all(parts, dest)
    return [f.name for f in parts]
