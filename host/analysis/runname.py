"""The one rule for a campaign's name (imurec, currentsweep), applied before anything is claimed or powered: a clash found later has
already cost bench time. A campaign's name is its folder and the stem of every hub recording it makes.

No name given: `<step>-<MMDD-HHMMSS>` (`-2`, `-3`... when that is taken). A name in use is refused with the ways out; `--overwrite` moves the old
files to <state>/trash/<stamp>-<name>/ (nothing is deleted) and records again."""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from core import durable, paths
from host.served import runbundle


def add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("name", nargs="?", help="default: <step>-<MMDD-HHMMSS>")
    ap.add_argument(
        "--overwrite",
        action="store_true",
        help="a name in use: its old files move to <state>/trash and it is recorded again",
    )


def _files(folder: Path, records: Iterable[str]) -> list[Path]:
    """What of a campaign is on disk."""
    of_records = (f(r) for r in records for f in (runbundle.tape_file, runbundle.manifest_file, runbundle.doc_file))
    return [p for p in (folder, *of_records) if p.exists()]


def settle(
    name: str | None,
    step: str,
    folder_of: Callable[[str], Path],
    records_of: Callable[[str], Iterable[str]] = lambda name: (),
    *,
    overwrite: bool = False,
) -> str:
    """The campaign's name, free to record under; SystemExit with the ways out. `records_of(name)`: the hub recordings it will make."""
    if name is None:
        base = f"{step}-{time.strftime('%m%d-%H%M%S')}"
        name = next(
            n for n in (base, *(f"{base}-{k}" for k in range(2, 100))) if not _files(folder_of(n), records_of(n))
        )
    records = list(records_of(name))
    if bad := [r for r in (name, *records) if not paths.RECORD_NAME.fullmatch(r)]:
        raise SystemExit(
            f"name {bad[0]!r}: letters, digits, _ - . only, at most 64; nothing was powered or moved. Use a shorter or plainer name, or leave it out"
        )
    old = _files(folder_of(name), records)
    if not old:
        return name
    if not overwrite:
        raise SystemExit(
            f"name {name!r} is in use ({old[0]}): nothing was powered or moved. Use another name, leave the name out (a new one is made), "
            f"or --overwrite (the old files move to {runbundle.trash_dir()})"
        )
    dest = durable.free_name(runbundle.trash_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}")
    durable.move_all(old, dest)
    print(f"name {name!r}: {len(old)} old files moved to {dest}", flush=True)
    return name
