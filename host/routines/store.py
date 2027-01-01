"""The routines' folder: the one module that knows how a saved routine is laid out. A routine is two files beside each other,

  <name>.routine + .json  its document (model.meta_of: id, size, spacing, peak, recipe, a small preview) — a few KB, so a catalogue lists a thousand without
                        opening a table
  <name>.samples.bin    the table: the int32 little-endian bytes of `Routine.samples`, nothing else (n·6·4 bytes)

A saved routine is a compiled one (host/routines/compiled.py): its document carries the stamp it was compiled under and its id covers the table and the stamp.
Nothing here edits a routine: a changed plan is another routine, saved under its own name and id; the files of a saved one are never written over.

The samples are written first and the document second, each exclusively (a name that is there is never written over: FileExistsError becomes
NameTaken), so the document's presence is what makes a routine exist. Nothing is deleted: `delete` moves both into `.trash/` of the folder (one volume
by construction). Everything read back is checked before it is trusted (a file is untrusted input): its size, its schema, its id against its own
bytes. The id only catches damage; it is not a seal, and certification at run time is the real boundary.

One folder serves every hub of a deployment (SP2_ROUTINES_DIR: deploy/hooks/env.sh), so two processes write it. Each file is written whole and exclusively (a
temporary file made durable, then linked or renamed in: host/core durable), so a reader never sees half a routine and a name is taken by one writer only; a
save's other check (the same routine under another name) and a delete take an advisory lock on the folder (`.lock`, flock) so two hubs cannot both pass it."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from core import paths
from hwc.ops import durable
from host.routines import compiled, model
from host.routines.model import Routine, RoutineError

MAX_NAME = 40
MAX_DOC_BYTES = 256 * 1024
TRASH = ".trash"


class NameTaken(RoutineError):
    """A routine of that name (or its leftover file) is there, or the same routine (same id) is saved under `existing`."""

    def __init__(self, message: str, existing: str):
        super().__init__(message)
        self.existing = existing


def check_name(name) -> str:
    if not isinstance(name, str) or not paths.RECORD_NAME.fullmatch(name) or len(name) > MAX_NAME:
        raise RoutineError(
            f"routine name {name!r}: letters, digits, '_', '.' and '-' (not first), at most {MAX_NAME} characters"
        )
    return name


@contextlib.contextmanager
def _exclusive(root: Path) -> Iterator[None]:
    """One writer of the folder at a time, across processes and threads (flock on the folder's own `.lock`, held for a save's checks and writes)."""
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # (closing releases the lock)


def doc_file(root: Path, name: str) -> Path:
    return root / f"{check_name(name)}.routine.json"


def samples_file(root: Path, name: str) -> Path:
    return root / f"{check_name(name)}.samples.bin"


def _refuse_constant(token: str):
    raise ValueError(f"the constant {token} is not a number")


def read_doc(root: Path, name: str) -> dict:
    f = doc_file(root, name)
    try:
        size = f.stat().st_size
    except FileNotFoundError:
        saved = sorted(
            p.name.removesuffix(".routine.json") for p in root.glob("*.routine.json") if not p.name.startswith(".")
        )
        raise FileNotFoundError(
            f"routine {name!r}: there is no such routine (saved here: {', '.join(saved[:20]) or 'none'})"
        ) from None
    if size > MAX_DOC_BYTES:
        raise RoutineError(f"routine {name!r}: its document is {size} bytes, the most read is {MAX_DOC_BYTES}")
    try:
        doc = model.check_meta(json.loads(f.read_text(), parse_constant=_refuse_constant))
    except (ValueError, OSError) as e:
        raise RoutineError(f"routine {name!r}: {e}") from None
    if doc["name"] != name:
        raise RoutineError(f"routine {name!r}: its document says it is {doc['name']!r}")
    return doc


def meta(root: Path, name: str) -> dict:
    """The document of the routine `name`. FileNotFoundError: there is none; RoutineError: it is damaged."""
    return read_doc(root, name)


def load(root: Path, name: str) -> tuple[dict, Routine]:
    """(the document, the Routine) of `name`, the table read once and checked against the document's size and id. FileNotFoundError: there
    is none; RoutineError: damaged."""
    doc = read_doc(root, name)
    f = samples_file(root, name)
    want = doc["n"] * 6 * 4
    try:
        size = f.stat().st_size
        if size != want:
            raise RoutineError(f"routine {name!r}: its table is {size} bytes, its document says {want}")
        data = f.read_bytes()
    except FileNotFoundError:
        raise RoutineError(f"routine {name!r}: its table file is missing") from None
    if len(data) != want:
        raise RoutineError(f"routine {name!r}: its table changed while it was read ({len(data)} bytes, want {want})")
    r = Routine(np.frombuffer(data, dtype="<i4").reshape(-1, 6), doc["dt_us"])
    if r.id != doc["table"]:
        raise RoutineError(f"routine {name!r}: its table does not hash to its table id (damaged)")
    if doc["id"] != (r.id if doc["compiled"] is None else compiled.id_of(r.id, doc["compiled"])):
        raise RoutineError(f"routine {name!r}: its table and conditions do not hash to its id (damaged)")
    return doc, r


def listing(root: Path) -> list[dict]:
    """The documents of every routine, newest first; one that cannot be read is listed as {name, error} (a broken file is shown, not hidden)."""
    if not root.is_dir():
        return []
    out = []
    for f in root.glob("*.routine.json"):
        if f.name.startswith("."):
            continue
        name = f.name.removesuffix(".routine.json")
        try:
            out.append(read_doc(root, name))
        except (RoutineError, OSError) as e:  # (unreadable: a permission, a file gone while listing)
            try:
                created = int(f.stat().st_mtime)
            except OSError:
                created = 0
            out.append({"name": name, "error": str(e), "created": created})
    return sorted(out, key=lambda d: (d["created"], d["name"]), reverse=True)


def save(
    root: Path, name: str, r: Routine, recipe: dict | None, stamp: compiled.Stamp, now: float | None = None
) -> dict:
    """Save `r` compiled under `stamp` (host/routines/compiled.py stamp_of) as `name`; the document written is returned. NameTaken: the name is taken (or a
    file of it is left over), or this compiled routine (the same table under the same stamp) is already saved under another name (`existing`): it is the same
    routine whatever it is called, so it is not stored twice. The same table under another stamp is another routine and is saved."""
    check_name(name)
    with _exclusive(root):
        return _save(root, name, r, recipe, stamp, now)


def _save(root: Path, name: str, r: Routine, recipe: dict | None, stamp: compiled.Stamp, now: float | None) -> dict:
    doc = model.meta_of(name, r, recipe, stamp, now)
    for d in listing(
        root
    ):  # (before the name: saving a routine again under its own name is the same answer as under another)
        if d.get("id") == doc["id"]:
            raise NameTaken(f"this compiled routine is already saved as {d['name']!r}", d["name"])
    for f in (doc_file(root, name), samples_file(root, name)):
        if f.exists():
            raise NameTaken(f"routine name {name!r} is taken ({f.name} is there)", name)
    samples = samples_file(root, name)
    try:
        durable.write_file(samples, lambda out: out.write(r.samples.tobytes()), exclusive=True)
    except FileExistsError:
        raise NameTaken(f"routine name {name!r} was taken while it was saved", name) from None
    try:
        durable.write_file(
            doc_file(root, name), lambda out: out.write(json.dumps(doc, allow_nan=False).encode()), exclusive=True
        )
    except BaseException:
        samples.unlink(missing_ok=True)  # (ours: the exclusive write above is what created it)
        raise
    return doc


def delete(root: Path, name: str) -> None:
    """Move routine `name` (its document, then its table) into the folder's trash. FileNotFoundError: there is none. Nothing is unlinked."""
    with _exclusive(root):
        parts = [f for f in (doc_file(root, name), samples_file(root, name)) if f.exists()]
        if not doc_file(root, name).exists():
            raise FileNotFoundError(f"routine {name!r}: there is no such routine")
        dest = durable.free_name(root / TRASH / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}")
        try:
            durable.move_all(parts, dest)
        except FileNotFoundError:
            raise FileNotFoundError(f"routine {name!r}: it was deleted meanwhile") from None
