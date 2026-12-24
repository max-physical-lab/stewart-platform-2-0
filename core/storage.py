"""Where a kept record is now, and how to read it: the one answer for every analysis (#1007 follow-up).

A record's id is its path relative to the state dir (`tapes/real-1.tape.mcap`, `board/run-7/video.mjpg`). Retention (`hwc ops retain`, the table's
backup.retain) moves a file from the state dir to the offload disk and keeps its hash in the ledger; this module reads both:

    storage.locate(rel)  -> Location(where, path, sha256)
    storage.resolve(rel) -> a readable Path (the local file, else the offload copy), or FileNotFoundError saying why not

`where` is derived from the disks, never stored (a stored column drifts the day a file moves): local | both | offload | offline (the ledger says it
was moved, the drive is not mounted) | missing. A copy answers up to the time in its COMPLETE_TO (`complete_to`, `not_held`). The hash comes from the ledger (RETAINED.sha256, the old links/ARCHIVED.sha256) or, for a file
still here, MANIFEST.sha256. Analyses read through `resolve`, so a move never breaks one. stdlib only; reads, never writes or hashes a big file."""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatch
from functools import lru_cache
from pathlib import Path
from typing import Literal

from core import paths

Where = Literal["local", "both", "offload", "offline", "missing"]
LEDGERS = (
    "RETAINED.sha256",
    "links/ARCHIVED.sha256",
    "MANIFEST.sha256",
)  # newest meaning first; the manifest only knows what is still here


@dataclass(frozen=True)
class Location:
    rel: str
    where: Where
    path: Path | None  # what to open: the local file, else the offload copy (None: nothing readable now)
    sha256: str | None  # the hash on record (None: no ledger line): of the CONTENT, so it holds for a packed copy too
    encoding: Literal["gzip"] | None = (
        None  # the offload copy is `<rel>.gz`: `read_bytes` decompresses; `path` is the .gz
    )


def offload_root() -> Path | None:
    """The offload disk's folder (SP2_BACKUP_DEST first, else the table's backup.dest), None when neither names one. Whose copy it is: `offload_of`."""
    raw = os.environ.get("SP2_BACKUP_DEST") or (paths.endpoints().get("backup") or {}).get("dest")
    return Path(raw).expanduser() if raw else None


def offload_of(state: Path) -> Path | None:
    """The offload copy of the state root `state`, None when it has none. The table's backup.dest is the copy of the table's `state_dir` alone: a
    checkout's root, a scratch copy or a test's never reads the deployed machine's records. SP2_BACKUP_DEST is the copy of whichever root is in
    use. A service with its own `state_subdir` (SIM) has its copy in the same subfolder."""
    dest, table = offload_root(), paths.endpoints()
    if dest is None:
        return None
    root = _whole(state)
    if not os.environ.get("SP2_BACKUP_DEST") and root.resolve() != Path(table["state_dir"]).expanduser().resolve():
        return None
    return dest / state.relative_to(root)


def _whole(folder: Path) -> Path:
    """The state root, or the copy of one, that `folder` is a service's own part of; `folder` itself when it is none's."""
    parts = {s.get("state_subdir") for s in paths.endpoints()["services"].values()}
    return folder.parent if folder.name in parts else folder


UTC_FORM = "%Y-%m-%dT%H:%M:%SZ"


def complete_to(copy: Path) -> datetime | None:
    """Up to when `copy` lacks nothing: the time hwc's backup ends a whole copy with. A file closed before it is there (but run/ and *.part, which
    no copy holds); of a later one the copy cannot know. None: it does not say."""
    try:
        text = (_whole(copy) / "COMPLETE_TO").read_text(encoding="utf-8")
        return datetime.strptime(text.strip(), UTC_FORM).replace(tzinfo=UTC)
    except (OSError, ValueError):
        return None


def not_held(copy: Path, since: float | None = None) -> str:
    """What it says of a record that `copy` does not hold. `since`: the record ended no earlier (epoch s), when that is known."""
    to = complete_to(copy)
    if to is None:
        return f"the copy {copy} does not say up to when it is complete"
    if since is not None and since >= to.timestamp():
        return f"the copy {copy} does not know: it is complete to {to:{UTC_FORM}}"
    return f"not in the copy {copy}: it is complete to {to:{UTC_FORM}}, unknown after"


def _hashes(state: Path, offload: Path | None) -> dict[str, str]:
    """`rel -> sha256` from every ledger under the state dir (the drive's copy of one fills in what this dir lost); a line is `<64 hex>  <rel>`."""
    found: dict[str, str] = {}
    for root in (r for r in (offload, state) if r is not None):  # the state dir's own line wins
        for name in reversed(LEDGERS):
            try:
                text = (root / name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                if len(line) > 66 and line[64:66] == "  ":
                    found[line[66:]] = line[:64]
    return found


def ledger(state: Path, offload: Path | None) -> dict[str, str]:
    """`rel -> sha256` of every file the ledgers know (cached until a ledger changes)."""
    return _cached(str(state), str(offload) if offload else None, _stamp(state, offload))


@lru_cache(maxsize=4)
def _cached(state: str, offload: str | None, stamp: tuple[int, ...]) -> dict[str, str]:
    del stamp  # (only the cache key: the ledgers' sizes and mtimes, so a ledger that grew is read again)
    return _hashes(Path(state), Path(offload) if offload else None)


def _stamp(state: Path, offload: Path | None) -> tuple[int, ...]:
    out: list[int] = []
    for root in (r for r in (offload, state) if r is not None):
        for name in LEDGERS:
            try:
                s = (root / name).stat()
                out += [s.st_size, s.st_mtime_ns]
            except OSError:
                out += [-1, -1]
    return tuple(out)


def locate(rel: str, state: Path | None = None, offload: Path | None = None) -> Location:
    """Where `rel` is now. `state` defaults to the state dir, `offload` to the copy of it (`offload_of`)."""
    state = state or paths.state_dir()
    offload = offload if offload is not None else offload_of(state)
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError(f"{rel!r} is not a path under the state dir; give it relative (e.g. 'tapes/real-1.tape.mcap')")
    online = offload is not None and offload.is_dir()
    here = state / rel
    copy = _offload_copy(offload / rel) if online and offload is not None else None
    sha = ledger(state, offload).get(rel)
    if here.exists():
        return Location(rel, "both" if copy else "local", here, sha)
    if copy is not None:
        return Location(rel, "offload", copy[0], sha, copy[1])
    return Location(rel, "offline" if sha is not None and not online else "missing", None, sha)


def _offload_copy(there: Path) -> tuple[Path, Literal["gzip"] | None] | None:
    """The drive's copy of one record: the file itself, else its `.gz` (same content, smaller encoding)."""
    if there.exists():
        return there, None
    packed = there.with_name(there.name + ".gz")
    return (packed, "gzip") if packed.exists() else None


def resolve(rel: str, state: Path | None = None, offload: Path | None = None) -> Path:
    """A path to open for `rel`: the local file, else the offload copy. FileNotFoundError names what is wrong and what to do."""
    state = state or paths.state_dir()
    offload = offload if offload is not None else offload_of(state)
    loc = locate(rel, state, offload)
    if loc.path is not None:
        return loc.path
    if loc.where == "offline":
        raise FileNotFoundError(
            f"{rel} was moved to the offload disk (sha256 {loc.sha256}) and the drive is not mounted: mount it, or run on felix"
        )
    if loc.sha256 is not None:
        raise FileNotFoundError(
            f"{rel} is a record the ledger knows (sha256 {loc.sha256}), but neither the state dir nor the offload disk holds it: fetch it from the backup mirror"
        )
    # (a state dir with the mark came back from a copy)
    copies = ([state] if complete_to(state) else []) + ([offload] if offload is not None and offload.is_dir() else [])
    raise FileNotFoundError(
        "; ".join(
            [
                f"{rel} is not under the state dir or on the offload disk, and no ledger line names it: check the id (e.g. 'tapes/real-1.tape.mcap')",
                *map(not_held, copies),
            ]
        )
    )


def read_bytes(rel: str, state: Path | None = None, offload: Path | None = None) -> bytes:
    """The content of `rel` wherever it is and however the drive holds it (plain, or packed as `.gz`): what the ledger's sha256 is the hash of."""
    loc = locate(rel, state, offload)
    path = resolve(rel, state, offload)
    return gzip.decompress(path.read_bytes()) if loc.encoding == "gzip" else path.read_bytes()


def twins(folder: Path, state: Path | None = None, offload: Path | None = None) -> list[Path]:
    """The same folder on the other disk (state dir <-> offload disk), when it is there: retention moves a folder's files one at a time."""
    state = state or paths.state_dir()
    offload = offload if offload is not None else offload_of(state)
    if offload is None:
        return []
    here, state, offload = folder.resolve(), state.resolve(), offload.resolve()
    for root, other in ((state, offload), (offload, state)):
        if here.is_relative_to(root):
            there = other / here.relative_to(root)
            return [there] if there.is_dir() else []
    return []


def moved(folder: Path, state: Path | None = None, offload: Path | None = None) -> set[str]:
    """Names of the files a ledger says retention moved out of `folder` (empty for a folder outside the state dir and its offload copy)."""
    state = state or paths.state_dir()
    offload = offload if offload is not None else offload_of(state)
    here, state = folder.resolve(), state.resolve()
    root = next(
        (r for r in (state, offload.resolve() if offload else None) if r is not None and here.is_relative_to(r)), None
    )
    if root is None:
        return set()
    under = here.relative_to(root)
    return {Path(rel).name for rel in ledger(state, offload) if Path(rel).parent == under}


POLICY = paths.ROOT / "deploy" / "storage-policy.json"
UNOWNED_GB = 0.1  # a state-dir folder this big with no row of its own in the policy is named


def policy(path: Path | None = None) -> dict:
    return json.loads((path or POLICY).read_text(encoding="utf-8"))


SSD_VOL = (
    Path.home() / "butler/bin/ssd-vol"
)  # felix's guard of its scratch drive (the butler's SSD notes): identity, mount, mkdir; else the fallback
ASK_S = 5.0  # the longest a drive question may take: a process macOS has not let onto removable volumes waits on a prompt (jobdesk#80)
PLACED: dict[str, Path] = {}  # cache name -> where this process put it (asked once, checked at each use)


def _within(ask, timeout: float):
    """`ask()` in a thread the caller does not wait on past `timeout`; None when it did not come back (a held stat never returns)."""
    answer: list = []
    t = threading.Thread(target=lambda: answer.append(ask()), daemon=True)
    t.start()
    t.join(timeout)
    return answer[0] if answer else None


def cache_dir(name: str, var: str) -> Path:
    """Where the regenerable cache `name` (a ~/.cache row of the policy) is: $var if set; else, for a row with `scratch`, the scratch drive while
    its guard passes (felix's SSD-SCRATCH, the tier for regenerable caches: 10 GB of compiled models a day there, 12-14); else ~/.cache/<name>.
    The drive is asked once a process and checked at each use: one that goes away sends the next write home (a cache refills, nothing is lost),
    and no question waits past ASK_S."""
    if raw := os.environ.get(var):
        return Path(raw)
    row = next(r for r in policy()["elsewhere"] if r["path"] == f"~/.cache/{name}")
    home = Path(row["path"]).expanduser()
    if not (sub := row.get("scratch")):
        return home
    if (kept := PLACED.get(name)) is not None and (kept == home or _within(kept.is_dir, ASK_S)):
        return kept
    PLACED[name] = _scratch(sub, home)
    return PLACED[name]


def _scratch(sub: str, home: Path) -> Path:
    """`ssd-vol scratch-dir sub home`: the drive's folder (made), or home when the guard fails, the tool is missing or the answer does not come."""
    try:
        said = subprocess.run(
            [str(SSD_VOL), "scratch-dir", sub, str(home)], capture_output=True, text=True, timeout=ASK_S
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return home
    return Path(said) if said and Path(said).is_absolute() else home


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
        flag = (
            "  UNOWNED: add a row to deploy/storage-policy.json"
            if row["path"] == "*" and gb >= UNOWNED_GB and (state / name).is_dir()
            else ""
        )
        out.append(f"{gb:8.2f} GB  {name:28} {row['layer']:11} {row['enforcer']}{flag}")
    return out


def main() -> None:
    """python -m core.storage [report]: the state dir against deploy/storage-policy.json."""
    print("\n".join(report()))


if __name__ == "__main__":
    main()
