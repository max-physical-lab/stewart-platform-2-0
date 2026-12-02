"""A recorded run as one bundle: its tape (`<tapes>/<name>.tape.jsonl.gz`, the record), its replay document (`<runs>/<name>.json`, derived from the tape:
host/served/tape_export.py) and its manifest (a small JSON beside the tape, named `<name>.manifest` plus the JSON suffix, a few hundred bytes: what the run is, so a list never opens a tape).

`write_manifest` is called by tape_export.export (every tape that becomes a document gets one, whoever exported it); `listing` is the runs' catalogue
(a run recorded before the manifest is listed from what its files say, `legacy`); `trash` moves a bundle out of the runs (`<state>/trash/<stamp>-<name>/`:
a raw record is never deleted by a button). Light imports only: the served machine's process loads this without the simulator."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from core import paths

SCHEMA = "sp2.bundle/1"


def tape_file(name: str) -> Path:
    return paths.tapes_dir() / f"{name}.tape.jsonl.gz"


def doc_file(name: str) -> Path:
    return paths.runs_dir() / f"{name}.json"


def manifest_file(name: str) -> Path:
    return paths.tapes_dir() / f"{name}.manifest.json"


def trash_dir() -> Path:
    return paths.state_dir() / "trash"


def write_manifest(tape: Path, doc_path: Path, doc: dict, end: dict | None) -> Path:
    """The manifest of the bundle whose tape is `tape` and whose document `doc` was written to `doc_path`; written whole or not at all
    (a temporary file renamed). `end`: the tape's end line (None: a tape/0 file)."""
    meta = doc.get("meta") or {}
    t = doc.get("t") or [0.0]
    m = {"schema": SCHEMA, "name": doc["name"], "label": doc.get("label", doc["name"]), "kind": meta.get("kind"), "machine": meta.get("machine"),
         "ended": meta.get("ended"), "duration_s": t[-1], "samples": len(t), "ticks": (end or {}).get("ticks"), "events": len(meta.get("events") or ()),
         "tape": {"file": tape.name, "bytes": tape.stat().st_size, "sha256": hashlib.sha256(tape.read_bytes()).hexdigest()},
         "doc": {"file": doc_path.name, "bytes": doc_path.stat().st_size}}
    out = tape.with_name(f"{doc['name']}.manifest.json")
    part = out.with_name(out.name + f".{os.getpid()}.part")
    try:
        part.write_text(json.dumps(m))
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    return out


def _entry(doc: Path) -> dict:
    """One bundle's catalogue line: the manifest's, or (a run recorded before it) what its files say."""
    name = doc.stem
    mf, tp = manifest_file(name), tape_file(name)
    try:
        m = json.loads(mf.read_text())
    except (OSError, ValueError):
        m = None
    if isinstance(m, dict) and m.get("schema") == SCHEMA:
        return {**m, "at": doc.stat().st_mtime, "tape_present": tp.exists()}
    return {"name": name, "label": name, "kind": None, "machine": None, "ended": None, "duration_s": None, "samples": None, "legacy": True,
            "at": doc.stat().st_mtime, "tape_present": tp.exists(), "doc": {"file": doc.name, "bytes": doc.stat().st_size}}


def listing() -> list[dict]:
    """Every run of the runs folder, newest first (the replay page's own list is hwc's index of the folder: this one says more)."""
    d = paths.runs_dir()
    docs = [f for f in d.glob("*.json") if f.name != "index.json"] if d.is_dir() else []
    return sorted((_entry(f) for f in docs), key=lambda e: e["at"], reverse=True)


def trash(name: str) -> Path:
    """Move the bundle `name` (its document, tape and manifest) into the trash folder; FileNotFoundError when there is no such run."""
    if not paths.RECORD_NAME.fullmatch(name) or not doc_file(name).is_file():
        raise FileNotFoundError(f"run {name!r}: there is no such recording")
    dest = trash_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}"
    dest.mkdir(parents=True, exist_ok=False)
    for f in (doc_file(name), tape_file(name), manifest_file(name)):
        if f.exists():
            shutil.move(str(f), dest / f.name)
    return dest
