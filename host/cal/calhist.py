"""The calibration file's history: one gzip snapshot per rev in <calibration stem>.history/, and an index of them (stdlib only).

`NNNNNN-<UTC stamp>-<actor>.json.gz` holds the whole file as it was after that rev (its canonical bytes; rev 0 is a legacy file's own bytes);
`import-NNN-<mtime>-<name>.json.gz` is a file brought in by the calimport tool (removed in 3417ee79; not a live rev). `index.jsonl` has one row per snapshot and is only
an accelerator: the directory listing is the truth, a missing row is rebuilt from the snapshot. A snapshot of a rev the live file never reached
(a crash between the snapshot and the replace) is dropped by `history`, and a new write of that rev removes it."""

from __future__ import annotations

import contextlib
import fcntl
import gzip
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from hwc.ops import durable

INDEX = "index.jsonl"
_SNAP = re.compile(r"^(\d{6})-[0-9TZ]+-.*\.json\.gz$")
_IMPORT = re.compile(r"^import-(\d{3})-.*\.json\.gz$")


@dataclass(frozen=True)
class Entry:
    rev: int
    at: str
    actor: str
    reason: str
    keys: tuple[str, ...]
    sha256: str
    file: Path
    import_seq: int | None = None
    source: str = ""  # what the write was for (`write.origin.source`)


def canonical(doc: dict) -> bytes:
    """The one byte layout of a calibration file (sorted keys, 1-space indent, UTF-8, a final newline)."""
    return (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tag(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)


class LockBusy(TimeoutError):
    """The lock stayed taken for the whole timeout; str() names who holds it."""


@contextmanager
def flock(lock_path: Path, timeout: float, tag: str):
    """An exclusive flock on `lock_path` (created on first use; `tag` is written into it, for a person looking: who holds it)."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LockBusy(os.pread(fd, 80, 0).decode(errors="replace").strip() or "unknown") from None
                time.sleep(0.005)
        try:
            with contextlib.suppress(OSError):  # (a full disk takes no tag, and the lock needs none)
                os.ftruncate(fd, 0)
                os.write(fd, f"{tag}\n".encode())
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _put(hdir: Path, name: str, data: bytes, fsync: bool) -> Path:
    """gzip `data` into hdir/name through the durable writer (hwc.ops.durable): the old file or the new one, never half."""
    hdir.mkdir(parents=True, exist_ok=True)
    dest = hdir / name
    durable.replace_file(dest, gzip.compress(data, mtime=0), fullsync=fsync)
    return dest


def write_snapshot(hdir: Path, rev: int, actor: str, at: str, data: bytes, *, fsync: bool = True) -> Path:
    """The snapshot of `rev`; an earlier snapshot of the same rev (an orphan of a crash) is removed."""
    for old in list(hdir.glob(f"{rev:06d}-*.json.gz")) if hdir.is_dir() else ():
        old.unlink(missing_ok=True)
    return _put(hdir, f"{rev:06d}-{at.replace('-', '').replace(':', '')}-{_tag(actor)}.json.gz", data, fsync)


def _torn_tail(path: Path) -> bool:
    """True when the log does not end in a newline: a crash cut its last row. The next row starts on its own line, or it is lost too."""
    try:
        with open(path, "rb") as f:
            n = f.seek(0, os.SEEK_END)
            if n == 0:
                return False
            f.seek(n - 1)
            return f.read(1) != b"\n"
    except FileNotFoundError:
        return False


def append_log(path: Path, row: dict, *, fsync: bool = True) -> None:
    """`row` as one JSON line at the end of the append-only log `path` (its folder made on first use), after a repaired torn tail; OSError when
    the log cannot take it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lead = "\n" if _torn_tail(path) else ""
    with open(path, "a", encoding="utf-8") as f:
        f.write(lead + json.dumps(row, sort_keys=True) + "\n")
        f.flush()
        if fsync:
            os.fsync(f.fileno())


def append_index(hdir: Path, row: dict, *, fsync: bool = True) -> None:
    append_log(hdir / INDEX, row, fsync=fsync)


def read_log(path: Path) -> list[dict]:
    """The rows of the append-only log `path`, in order; a line that is no JSON (cut by a crash, a bad byte in it) is left out. OSError when it cannot be read (missing: none)."""
    try:
        lines = path.read_bytes().splitlines()  # (each line decoded on its own, by json.loads)
    except FileNotFoundError:
        return []
    rows = []
    for ln in lines:
        try:
            row = json.loads(ln)
        except ValueError:  # (a UnicodeDecodeError is one)
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _rows(hdir: Path) -> list[dict]:
    try:
        return read_log(hdir / INDEX)
    except OSError:
        return []


def last_rev(hdir: Path) -> int:
    """The highest live rev the index knows (0 when none)."""
    return max(
        (r["rev"] for r in _rows(hdir) if r.get("import_seq") is None and isinstance(r.get("rev"), int)), default=0
    )


def has_rev(hdir: Path, rev: int) -> bool:
    return hdir.is_dir() and any(hdir.glob(f"{rev:06d}-*.json.gz"))


def last_digest(hdir: Path) -> str | None:
    """sha256 of the bytes the index recorded for the highest live rev (None: no live rev). The live file must still be exactly these bytes."""
    rows = [r for r in _rows(hdir) if r.get("import_seq") is None and isinstance(r.get("rev"), int)]
    return max(rows, key=lambda r: r["rev"]).get("sha256") if rows else None


def _entry(hdir: Path, name: str, row: dict | None) -> Entry:
    file = hdir / name
    if row is not None:
        return Entry(
            row["rev"],
            row.get("at", ""),
            row.get("actor", ""),
            row.get("reason", ""),
            tuple(row.get("keys", ())),
            row.get("sha256", ""),
            file,
            row.get("import_seq"),
            (row.get("origin") or {}).get("source", ""),
        )
    data = gzip.decompress(
        file.read_bytes()
    )  # (no index row: rebuilt from the snapshot itself, an import's seq from its name)
    rev = int(name[:6]) if _SNAP.match(name) else 0
    w = (json.loads(data).get("write") or {}) if rev else {}
    m = _IMPORT.match(name)
    return Entry(
        rev,
        w.get("at", ""),
        w.get("actor", "adopt" if _SNAP.match(name) else ""),
        w.get("reason", ""),
        tuple(w.get("keys", ())),
        digest(data),
        file,
        int(m[1]) if m else None,
        (w.get("origin") or {}).get("source", ""),
    )


def history(hdir: Path, live_rev: int) -> list[Entry]:
    """Live revs (ascending, none above `live_rev`), then the imports (by their sequence)."""
    if not hdir.is_dir():
        return []
    by_file = {r.get("file"): r for r in _rows(hdir)}
    live: dict[int, Entry] = {}
    imports: list[Entry] = []
    for p in sorted(hdir.glob("*.json.gz")):
        if _SNAP.match(p.name):
            rev = int(p.name[:6])
            if rev <= live_rev:
                live[rev] = _entry(hdir, p.name, by_file.get(p.name))
        elif p.name.startswith("import-"):
            imports.append(_entry(hdir, p.name, by_file.get(p.name)))
    return [live[r] for r in sorted(live)] + sorted(imports, key=lambda e: e.import_seq or 0)


def read_entry(e: Entry) -> bytes:
    return gzip.decompress(e.file.read_bytes())


def snapshot(hdir: Path, live_rev: int, rev: int) -> dict:
    for e in history(hdir, live_rev):
        if e.import_seq is None and e.rev == rev:
            return json.loads(read_entry(e))
    raise KeyError(f"no snapshot of rev {rev} in {hdir}")


def diff(a: dict, b: dict) -> dict[str, tuple]:
    """Top-level key -> (a's value, b's value), for the keys that differ."""
    return {k: (a.get(k), b.get(k)) for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}
