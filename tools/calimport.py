"""Import the hand-made calibration snapshots (felix ~/tmp/sp2) into a calibration's history: bytes verbatim, in mtime order, idempotent.

    uv run python tools/calimport.py --from DIR --into CALPATH [--dry]

DIR's `calibration.pre-*.json` and `calibrations/*.json` become `import-NNN-<mtime>-<name>.json.gz` in CALPATH's history directory
(rev 0, not live revs: host/calhist.py). Only the history directory is written, under the store's lock; the sources and the live file
are only read. The key set is not checked: a snapshot from before current_ma existed is kept as it is (its sign history is evidence).
A dry run lists the sources and writes nothing, takes no lock. Any source that is not a JSON object refuses the whole run before a write.

Exit: 0 done, 2 bad input, 3 the store's lock stayed taken.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # run as a script: the repo root is not on the path

from host import calhist  # noqa: E402
from host.calstore import CalStore  # noqa: E402

LOCK_TIMEOUT = 10.0  # seconds to wait for the store's lock (the same wait CalStore gives a CLI)


class Refused(Exception):
    """A source that cannot be imported; nothing has been written when it is raised."""


def sources(src: Path) -> list[Path]:
    """DIR's snapshots, oldest mtime first (then by name): the order the import sequence follows."""
    found = [*src.glob("calibration.pre-*.json"), *(src / "calibrations").glob("*.json")]
    return sorted((p for p in found if p.is_file()), key=lambda p: (p.stat().st_mtime_ns, p.name))


def check(files: list[Path]) -> None:
    """Every source must parse as a JSON object: checked up front so a bad file never leaves a half-imported history."""
    for p in files:
        try:
            doc = json.loads(p.read_bytes())
        except (OSError, ValueError) as e:
            raise Refused(f"{p}: {e}") from e
        if not isinstance(doc, dict):
            raise Refused(f"{p}: not a JSON object")


def dry_rows(files: list[Path], root: Path, have: dict[str, int]) -> list[str]:
    """One line per source: its order, path, mtime (UTC), sha8, top-level key count, signed_off, and what a real run does with it."""
    seen, nxt, out = dict(have), max(have.values(), default=0) + 1, []
    for i, p in enumerate(files, 1):
        data = p.read_bytes()
        sha = calhist.digest(data)
        if sha in seen:
            how = f"imported as import-{seen[sha]:03d}" if sha in have else "same bytes as an earlier source: skipped"
        else:
            seen[sha], how = nxt, f"new: import-{nxt:03d}"
            nxt += 1
        doc = json.loads(data)
        meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
        signed = doc.get("signed_off", meta.get("signed_off", "-"))
        mtime = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        out.append(f"{i:>3}  {str(p.relative_to(root)):<40} {mtime}  {sha[:8]}  keys={len(doc):<2} signed_off={signed!s:<5} {how}")
    return out


def refused(e: Exception) -> int:
    print(f"calimport: refused, nothing written: {e}", file=sys.stderr)
    return 2


def run(files: list[Path], into: Path) -> int:
    """Import every source under the store's lock; a source already in the history is skipped (idempotent).

    The sources are checked again under the lock, so a file rewritten since the dry check is refused before the first write.
    """
    store, added = CalStore(into), 0
    try:
        with calhist.flock(store.lock_path, LOCK_TIMEOUT, f"{os.getpid()} calimport"):
            check(files)
            for p in files:
                try:
                    entry = calhist.add_import(store.history_dir, p)
                except (OSError, ValueError) as e:  # (a source that changed under the lock: a rerun imports the rest)
                    print(f"calimport: {p}: {e}; {added} written before it, rerun to finish", file=sys.stderr)
                    return 2
                if entry is None:
                    print(f"skip   {p}: already imported")
                else:
                    added += 1
                    print(f"import import-{entry.import_seq:03d}  {p}  {entry.sha256[:8]}  {entry.file.name}")
            print(f"{added} imported, {len(files) - added} already there; history: {store.history_dir}")
    except calhist.LockBusy as e:
        print(f"calimport: busy: {store.lock_path.name} is held by {e}", file=sys.stderr)
        return 3
    except Refused as e:
        return refused(e)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import hand-made calibration snapshots into a calibration's history (bytes verbatim).")
    ap.add_argument("--from", dest="src", required=True, type=Path, metavar="DIR", help="the directory holding calibration.pre-*.json and calibrations/")
    ap.add_argument("--into", required=True, type=Path, metavar="CALPATH", help="the calibration file whose history gets them")
    ap.add_argument("--dry", action="store_true", help="list the sources; writes nothing and takes no lock")
    args = ap.parse_args(argv)

    src, into = args.src.expanduser(), args.into.expanduser()
    if not src.is_dir():
        print(f"calimport: {src} is not a directory", file=sys.stderr)
        return 2
    files = sources(src)
    if not files:
        print(f"calimport: no calibration.pre-*.json or calibrations/*.json under {src}", file=sys.stderr)
        return 2
    if not args.dry:
        return run(files, into)
    try:
        check(files)
    except Refused as e:
        return refused(e)
    print("\n".join(dry_rows(files, src, calhist.imports(CalStore(into).history_dir))))
    print(f"{len(files)} sources")
    return 0


if __name__ == "__main__":
    sys.exit(main())
