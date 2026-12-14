"""Where a kept record is now, and how to read it: the one answer for every analysis (#1007 follow-up).

A record's id is its path relative to the state dir (`tapes/real-1.tape.mcap`, `board/run-7/video.mjpg`). Retention (`hwc ops retain`, the table's
backup.retain) moves a file from the state dir to the cold drive and keeps its hash in the ledger; this module reads both:

    storage.locate(rel)  -> Location(where, path, sha256, cold_online)
    storage.resolve(rel) -> a readable Path (the local file, else the cold copy), or FileNotFoundError saying why not

`where` is derived from the disks, never stored (a stored column drifts the day a file moves): local | both | cold | offline (the ledger says it
was moved, the drive is not mounted) | missing. The hash comes from the ledger (RETAINED.sha256, the old links/ARCHIVED.sha256) or, for a file
still here, MANIFEST.sha256. Analyses read through `resolve`, so a move never breaks one. stdlib only; reads, never writes or hashes a big file."""

from __future__ import annotations

import gzip
import json
import os
from dataclasses import dataclass
from fnmatch import fnmatch
from functools import lru_cache
from pathlib import Path
from typing import Literal

from core import paths

Where = Literal["local", "both", "cold", "offline", "missing"]
LEDGERS = ("RETAINED.sha256", "links/ARCHIVED.sha256", "MANIFEST.sha256")  # newest meaning first; the manifest only knows what is still here


@dataclass(frozen=True)
class Location:
    rel: str
    where: Where
    path: Path | None  # what to open: the local file, else the cold copy (None: nothing readable now)
    sha256: str | None  # the hash on record (None: no ledger line): of the CONTENT, so it holds for a packed copy too
    cold_online: bool
    encoding: Literal["gzip"] | None = None  # the cold copy is `<rel>.gz` (core/storepack.py): `read_bytes` decompresses; `path` is the .gz


def cold_root() -> Path | None:
    """The cold copy of the state dir (the table's backup.dest, SP2_BACKUP_DEST first), None when the table names none."""
    raw = os.environ.get("SP2_BACKUP_DEST") or (paths.endpoints().get("backup") or {}).get("dest")
    return Path(raw).expanduser() if raw else None


def _hashes(state: Path, cold: Path | None) -> dict[str, str]:
    """`rel -> sha256` from every ledger under the state dir (the drive's copy of one fills in what this dir lost); a line is `<64 hex>  <rel>`."""
    found: dict[str, str] = {}
    for root in (r for r in (cold, state) if r is not None):  # the state dir's own line wins
        for name in reversed(LEDGERS):
            try:
                text = (root / name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                if len(line) > 66 and line[64:66] == "  ":
                    found[line[66:]] = line[:64]
    return found


def ledger(state: Path, cold: Path | None) -> dict[str, str]:
    """`rel -> sha256` of every file the ledgers know (cached until a ledger changes)."""
    return _cached(str(state), str(cold) if cold else None, _stamp(state, cold))


@lru_cache(maxsize=4)
def _cached(state: str, cold: str | None, stamp: tuple[int, ...]) -> dict[str, str]:
    del stamp  # (only the cache key: the ledgers' sizes and mtimes, so a ledger that grew is read again)
    return _hashes(Path(state), Path(cold) if cold else None)


def _stamp(state: Path, cold: Path | None) -> tuple[int, ...]:
    out: list[int] = []
    for root in (r for r in (cold, state) if r is not None):
        for name in LEDGERS:
            try:
                s = (root / name).stat()
                out += [s.st_size, s.st_mtime_ns]
            except OSError:
                out += [-1, -1]
    return tuple(out)


def locate(rel: str, state: Path | None = None, cold: Path | None = None) -> Location:
    """Where `rel` is now. `state`/`cold` default to the state dir and the table's backup.dest (tests give their own)."""
    state = state or paths.state_dir()
    cold = cold if cold is not None else cold_root()
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError(f"{rel!r} is not a path under the state dir; give it relative (e.g. 'tapes/real-1.tape.mcap')")
    online = cold is not None and cold.is_dir()
    here = state / rel
    copy = _cold_copy(cold / rel) if online and cold is not None else None
    sha = ledger(state, cold).get(rel)
    if here.exists():
        return Location(rel, "both" if copy else "local", here, sha, online)
    if copy is not None:
        return Location(rel, "cold", copy[0], sha, online, copy[1])
    return Location(rel, "offline" if sha is not None and not online else "missing", None, sha, online)


def _cold_copy(there: Path) -> tuple[Path, Literal["gzip"] | None] | None:
    """The drive's copy of one record: the file itself, else its `.gz` (core/storepack.py: same content, smaller encoding)."""
    if there.exists():
        return there, None
    packed = there.with_name(there.name + ".gz")
    return (packed, "gzip") if packed.exists() else None


def resolve(rel: str, state: Path | None = None, cold: Path | None = None) -> Path:
    """A path to open for `rel`: the local file, else the cold copy. FileNotFoundError names what is wrong and what to do."""
    loc = locate(rel, state, cold)
    if loc.path is not None:
        return loc.path
    if loc.where == "offline":
        raise FileNotFoundError(f"{rel} was moved to the cold drive (sha256 {loc.sha256}) and the drive is not mounted: mount it, or run on felix")
    raise FileNotFoundError(f"{rel} is not under the state dir or on the cold drive, and no ledger line names it: check the id (e.g. 'tapes/real-1.tape.mcap')")


def read_bytes(rel: str, state: Path | None = None, cold: Path | None = None) -> bytes:
    """The content of `rel` wherever it is and however the drive holds it (plain, or packed as `.gz`): what the ledger's sha256 is the hash of."""
    loc = locate(rel, state, cold)
    path = resolve(rel, state, cold)
    return gzip.decompress(path.read_bytes()) if loc.encoding == "gzip" else path.read_bytes()


POLICY = paths.ROOT / "deploy" / "storage-policy.json"
UNOWNED_GB = 0.1  # a state-dir folder this big with no row of its own in the policy is named


def policy(path: Path | None = None) -> dict:
    return json.loads((path or POLICY).read_text(encoding="utf-8"))


def row_for(name: str, rows: list[dict]) -> dict:
    """The policy row of a state-dir entry: the first whose `path` matches it (`*` is the catch-all at the end)."""
    return next(r for r in rows if fnmatch(name, r["path"]))


def report(state: Path | None = None) -> list[str]:
    """One line per state-dir entry (largest first): GB on disk, its layer and enforcer in the policy; UNOWNED for a big folder only the catch-all covers."""
    state = state or paths.state_dir()
    rows = policy()["state"]["producers"]
    sized: list[tuple[float, str]] = []
    for entry in state.iterdir():
        files = [entry] if entry.is_file() else [f for f in entry.rglob("*") if f.is_file()]
        sized.append((sum(f.stat().st_blocks * 512 for f in files if f.exists()) / 1e9, entry.name))
    out = []
    for gb, name in sorted(sized, reverse=True):
        row = row_for(name, rows)
        flag = "  UNOWNED: add a row to deploy/storage-policy.json" if row["path"] == "*" and gb >= UNOWNED_GB and (state / name).is_dir() else ""
        out.append(f"{gb:8.2f} GB  {name:28} {row['layer']:11} {row['enforcer']}{flag}")
    return out


def main() -> None:
    """python -m core.storage [report]: the state dir against deploy/storage-policy.json."""
    print("\n".join(report()))


if __name__ == "__main__":
    main()
