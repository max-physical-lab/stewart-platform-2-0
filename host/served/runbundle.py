"""A recorded run as one bundle: its tape (`<tapes>/<name>.tape.mcap`, the record; a `.tape.jsonl.gz` from before MCAP is read as it is), its replay document (`<runs>/<name>.json`, derived from the tape:
host/served/tape_export.py) and its manifest (a small JSON beside the tape, named `<name>.manifest` plus the JSON suffix, a few hundred bytes: what the run is, so a list never opens a tape).

`write_manifest` is called by tape_export.export (every tape that becomes a document gets one, whoever exported it); `listing` is the runs' catalogue
(a run recorded before the manifest is listed from what its files say, `legacy`); `trash` moves a bundle out of the runs (`<state>/trash/<stamp>-<name>/`:
a raw record is never deleted by a button; nothing empties the trash: it is the operator's folder). Light imports only: the served machine's process loads this without the simulator."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from core import paths
from hwc.ops import durable
from host.base import ballscore
from host.tapes import tapename
from host.served.runlocations import RunLocations

SCHEMA = "sp2.bundle/1"


def tape_file(name: str, directory: Path | None = None) -> Path:
    """The recording's tape: the MCAP file; the gzip one a recording from before MCAP left, where only that is there."""
    if directory is None:
        return RunLocations().tape(name)
    d = directory
    new, old = d / f"{name}{tapename.SUFFIX}", d / f"{name}{tapename.OLD_SUFFIX}"
    return old if old.exists() and not new.exists() else new


def doc_file(name: str) -> Path:
    files = RunLocations()
    return files.find(files.runs / f"{name}.json")


def manifest_file(name: str, files: RunLocations | None = None) -> Path:
    files = files or RunLocations()
    return files.find(files.tapes / f"{name}.manifest.json")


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
        "ball": ballscore.kept_ball(
            (meta.get("ball") or {}).get("score")
        ),  # a Balance trial's verdict (host/base/ballscore.py ball_score), else null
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


def manifest_fields(doc: Path, files: RunLocations | None = None) -> dict | None:
    """The manifest of the run document `doc` (<runs>/<name>.json; its manifest is `manifest_file(doc.stem)`), or None. The manifest is written
    after its document (tape_export.export), so one whose `doc.bytes` is not the document's size is an earlier export's and is not used: the
    catalogue and the replay list then read what the document says."""
    try:
        m = json.loads(manifest_file(doc.stem, files).read_text())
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
    return {**m, "ball": ballscore.kept_ball(m["ball"])} if "ball" in m else m


STAMPED = re.compile(r"real-.+-\w+-\d{4}-\d{6}")  # a name the host made (realrecord.stamp_name), not one a person typed


def titled(entry: Mapping[str, Any]) -> dict[str, Any]:
    """What a person calls the recording, and whether the hub made it unasked: {title, auto}. The one reading of a label for every list
    (the pages', the CLI's): the routine it played, the name or label a person gave, else what kind it is; never the board's serial."""
    name, label = str(entry["name"]), str(entry.get("label") or entry["name"])
    said = label.rpartition(" machine: ")[2]
    auto = said == "powered" or (label == name and STAMPED.fullmatch(name) is not None and "-auto-" in name)
    routine = (entry.get("routine") or {}).get("name")
    unnamed = STAMPED.fullmatch(name) is not None and said in ("session", name)
    title = routine or ("Automatic" if auto else "Recording" if unnamed else name if said == "session" else said)
    return {"title": title, "auto": auto}


def doc_title(doc: Mapping[str, Any]) -> str:
    """The title of a run read from its file (the routine is in its meta there)."""
    return titled({**doc, "routine": (doc.get("meta") or {}).get("routine")})["title"]


def _entry(doc: Path, files: RunLocations) -> dict | None:
    """One bundle's catalogue line: the manifest's, or (a run recorded before it) what its files say. None: the run left while it was read."""
    name = doc.stem
    try:
        at, size = doc.stat().st_mtime, doc.stat().st_size
    except FileNotFoundError:
        return None
    m = manifest_fields(doc, files)
    if m is not None:
        return {**m, **titled(m), "at": at, "tape_present": _record(files, name, m).is_file()}
    return {
        "name": name,
        "label": name,
        **titled({"name": name}),
        "kind": None,
        "machine": None,
        "ended": None,
        "duration_s": None,
        "samples": None,
        "legacy": True,
        "at": at,
        "tape_present": files.tape(name).is_file(),
        "doc": {"file": doc.name, "bytes": size},
    }


def listing() -> list[dict]:
    """Every run of the runs folder, newest first (the replay page's own list is hwc's index of the folder: this one says more)."""
    files = RunLocations()
    rows = (e for f in files.documents() if (e := _entry(f, files)) is not None)
    return sorted(rows, key=lambda e: e["at"], reverse=True)


def _replay_fields(doc: Path, files: RunLocations, at: float) -> dict | None:
    """A run's fields for the replay page's list: called what every list calls it, and when (its rows have the one line)."""
    m = manifest_fields(doc, files)
    when = time.strftime("%m/%d %H:%M", time.localtime(at))
    return None if m is None else {**m, "label": f"{titled(m)['title']} · {when}"}


def replay_index(runs: Path) -> list[dict]:
    """The replay page sees the same union as Recorder, even after a drive reconnect or a local reindex."""
    from hwc import run as hwcrun

    files = RunLocations(runs.parent)
    docs = files.documents()
    stamps = {}
    for doc in docs:
        try:
            stamps[doc] = doc.stat().st_mtime_ns
        except FileNotFoundError:
            continue
    return [
        hwcrun.index_entry(doc, lambda _name, path=doc: _replay_fields(path, files, stamps[path] / 1e9))
        for doc in sorted(stamps, key=stamps.__getitem__, reverse=True)
    ]


def _record(files: RunLocations, name: str, manifest: dict | None) -> Path:
    """An export can name a tape with another stem."""
    tape = (manifest or {}).get("tape")
    leaf = tape.get("file") if isinstance(tape, dict) else None
    if isinstance(leaf, str) and Path(leaf).name == leaf and leaf.endswith((tapename.SUFFIX, tapename.OLD_SUFFIX)):
        return files.find(files.tapes / leaf)
    return files.tape(name)


def trash(name: str) -> list[str]:
    """Move the local parts together, document last. Retained originals stay on their disk."""
    files = RunLocations()
    if not paths.RECORD_NAME.fullmatch(name) or name == "index":
        raise FileNotFoundError(f"run {name!r}: there is no such recording")
    doc = files.find(files.runs / f"{name}.json")
    if not doc.is_file():
        raise FileNotFoundError(f"run {name!r}: there is no such recording")
    tape = _record(files, name, manifest_fields(doc, files))
    parts = [f for f in (tape, manifest_file(name, files)) if f.is_file()]
    parts.append(doc)
    files.discard(name, parts)
    return [f.name for f in parts]
