"""The calibration file's history: one gzip snapshot per rev in <calibration stem>.history/, and an index of them (stdlib only).

`NNNNNN-<UTC stamp>-<actor>.json.gz` holds the whole file as it was after that rev (its canonical bytes; rev 0 is a legacy file's own bytes);
`import-NNN-<mtime>-<name>.json.gz` is a file brought in by the calimport tool (removed in 3417ee79; not a live rev). `index.jsonl` has one row per snapshot and is only
an accelerator: the directory listing is the truth, a missing row is rebuilt from the snapshot. A snapshot of a rev the live file never reached
(a crash between the snapshot and the replace) is dropped by `history`, and a new write of that rev removes it."""

from __future__ import annotations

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


def canonical(doc: dict) -> bytes:
    """The one byte layout of a calibration file (sorted keys, 1-space indent, UTF-8, a final newline)."""
    return (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tag(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)


def fsync_dir(path: Path) -> None:
    """fsync a directory, so a rename in it survives power loss."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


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
            os.ftruncate(fd, 0)
            os.write(fd, f"{tag}\n".encode())
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def replace_file(path: Path, data: bytes, *, fullsync: bool = True) -> None:
    """Write `data` over `path` through a temporary file and os.replace (a reader sees the old file or the new one, never half)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            if fullsync:  # (macOS: fsync alone does not reach the platter, F_FULLFSYNC does; Linux has none)
                full = getattr(fcntl, "F_FULLFSYNC", None)
                fcntl.fcntl(f.fileno(), full) if full is not None else os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    if fullsync:
        fsync_dir(path.parent)


def _put(hdir: Path, name: str, data: bytes, fsync: bool) -> Path:
    """gzip `data` into hdir/name through a temporary file and a rename (a reader sees the old file or the new one, never half)."""
    hdir.mkdir(parents=True, exist_ok=True)
    tmp, dest = hdir / f".tmp-{os.getpid()}-{name}", hdir / name
    try:
        with open(tmp, "wb") as f:
            f.write(gzip.compress(data, mtime=0))
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        os.rename(tmp, dest)  # (not os.replace: the crash test fails the live file's replace only)
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def write_snapshot(hdir: Path, rev: int, actor: str, at: str, data: bytes, *, fsync: bool = True) -> Path:
    """The snapshot of `rev`; an earlier snapshot of the same rev (an orphan of a crash) is removed."""
    for old in list(hdir.glob(f"{rev:06d}-*.json.gz")) if hdir.is_dir() else ():
        old.unlink(missing_ok=True)
    return _put(hdir, f"{rev:06d}-{at.replace('-', '').replace(':', '')}-{_tag(actor)}.json.gz", data, fsync)


def _torn_tail(path: Path) -> bool:
    """True when the index does not end in a newline: a crash cut its last row. The next row starts on its own line, or it is lost too."""
    try:
        with open(path, "rb") as f:
            n = f.seek(0, os.SEEK_END)
            if n == 0:
                return False
            f.seek(n - 1)
            return f.read(1) != b"\n"
    except FileNotFoundError:
        return False


def append_index(hdir: Path, row: dict, *, fsync: bool = True) -> None:
    hdir.mkdir(parents=True, exist_ok=True)
    path = hdir / INDEX
    lead = "\n" if _torn_tail(path) else ""
    with open(path, "a", encoding="utf-8") as f:
        f.write(lead + json.dumps(row, sort_keys=True) + "\n")
        f.flush()
        if fsync:
            os.fsync(f.fileno())


def _rows(hdir: Path) -> list[dict]:
    try:
        lines = (hdir / INDEX).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for ln in lines:
        try:
            row = json.loads(ln)
        except ValueError:  # (a line cut by a crash)
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def last_rev(hdir: Path) -> int:
    """The highest live rev the index knows (0 when none)."""
    return max((r["rev"] for r in _rows(hdir) if r.get("import_seq") is None and isinstance(r.get("rev"), int)), default=0)


def has_rev(hdir: Path, rev: int) -> bool:
    return hdir.is_dir() and any(hdir.glob(f"{rev:06d}-*.json.gz"))


def last_digest(hdir: Path) -> str | None:
    """sha256 of the bytes the index recorded for the highest live rev (None: no live rev). The live file must still be exactly these bytes."""
    rows = [r for r in _rows(hdir) if r.get("import_seq") is None and isinstance(r.get("rev"), int)]
    return max(rows, key=lambda r: r["rev"]).get("sha256") if rows else None


def _entry(hdir: Path, name: str, row: dict | None) -> Entry:
    file = hdir / name
    if row is not None:
        return Entry(row["rev"], row.get("at", ""), row.get("actor", ""), row.get("reason", ""), tuple(row.get("keys", ())),
                     row.get("sha256", ""), file, row.get("import_seq"))
    data = gzip.decompress(file.read_bytes())  # (no index row: rebuilt from the snapshot itself, an import's seq from its name)
    rev = int(name[:6]) if _SNAP.match(name) else 0
    w = (json.loads(data).get("write") or {}) if rev else {}
    m = _IMPORT.match(name)
    return Entry(rev, w.get("at", ""), w.get("actor", "adopt" if _SNAP.match(name) else ""), w.get("reason", ""),
                 tuple(w.get("keys", ())), digest(data), file, int(m[1]) if m else None)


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


def imports(hdir: Path) -> dict[str, int]:
    """sha256 -> import_seq of every import on disk: the index's rows, plus an import file whose row a crash cut off (its seq is in its name).

    add_import skips these and a dry run reports them, so both see the same set; the files are the truth (the index is an accelerator).
    """
    out = {r["sha256"]: r["import_seq"] for r in _rows(hdir) if r.get("import_seq") is not None and "sha256" in r}
    for p in sorted(hdir.glob("import-*.json.gz")) if hdir.is_dir() else ():
        m = _IMPORT.match(p.name)
        if m and int(m[1]) not in out.values():
            out.setdefault(digest(gzip.decompress(p.read_bytes())), int(m[1]))
    return out


def add_import(hdir: Path, src: Path, *, fsync: bool = True) -> Entry | None:
    """Keep `src` (a JSON object file) byte for byte as an import; None when the history already has its sha256 (idempotent)."""
    data = src.read_bytes()
    if not isinstance(json.loads(data), dict):
        raise ValueError(f"{src}: not a JSON object")
    sha, known = digest(data), imports(hdir)
    if sha in known:
        return None
    seq = max(known.values(), default=0) + 1
    mtime = datetime.fromtimestamp(src.stat().st_mtime, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = f"import-{seq:03d}-{mtime}-{_tag(src.name)}.json.gz"
    _put(hdir, name, data, fsync)
    row = {"rev": 0, "import_seq": seq, "src": str(src), "mtime": mtime, "sha256": sha, "bytes": len(data), "file": name,
           "actor": "import", "at": now(), "reason": f"import {src.name}", "keys": []}
    append_index(hdir, row, fsync=fsync)
    return _entry(hdir, name, row)
