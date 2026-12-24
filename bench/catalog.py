"""Every record kept on disk, found by what it was a run of (#1005). Read from the files themselves, so there is no second log to keep true.

    SP2_STATE_DIR=~/sp2-state uv run python -m bench.catalog [--root DIR]... [--commit X] [--fw N] [--machine real|emu] [--who S]
                                                             [--text S] [--since YYYY-MM-DD] [--json]

One row for each tape (what its header pins: commit, firmware, calibration, rig, machine) and for each link log (the powered periods no tape
covers, #1004; `segments` raw segments of it found on either disk, `gaps` numbers missing between them). Why a run was made, by whom and on which ball is joined on where someone wrote it down: the REAL windows noted in
<root>/windows.jsonl (by time) and agentbench's <root>/agentbench/index.jsonl (by record folder). `--root` adds a copy kept elsewhere (the offload
drive); without it the state dir is read, then its offload copy when the drive is mounted (`--no-offload` leaves the drive asleep). The first root is
the state dir and the rest are copies of it: every row says where its record is (`where`: local | offload | both), its `rel` (the id for
core.storage.resolve, which finds it wherever retention moved it) and its `sha256` where a ledger holds one. A link row's `rel` is what
`python -m host.shadow.replay` takes: the log replayed through the simulator against what the real machine read, with its own calibration and rig.
A search that finds nothing says so on stderr, with up to when each copy it read is complete (core.storage.not_held)."""

from __future__ import annotations

import argparse
import calendar
import itertools
import json
import re
import sys
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from core import paths, storage
from host.base import eventlog
from host.tapes import tape, tapename

Row = dict[str, Any]
LINK = re.compile(r"link-(\d{8}-\d{6})\.jsonl$")
PINS = ("git", "fw", "cfg", "calibration_sha", "rig_sha", "robot_hash", "machine")
LINK_HEAD = (
    40  # lines: a link log says what it is (its session and firmware events) before its first health lines fill it
)


def _json_lines(path: Path) -> Iterator[Row]:
    """The objects of a JSON-lines file; a missing file or a line cut short by a kill gives nothing."""
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    yield d
    except OSError:
        return


def _tape(path: Path) -> Row:
    head = tape.header_of(str(path))
    if not head:
        raise ValueError("no header line: not a tape, or one cut before its first line")
    meta = head.get("meta") or {}
    stem = tapename.stem_of(path)
    manifest: Row = next(_json_lines(path.with_name(f"{stem}.manifest.json")), {})
    end = path.stat().st_mtime  # (written when the run ended)
    return {
        "kind": "tape",
        "name": stem,
        "start": end - (manifest.get("duration_s") or 0.0),
        "end": end,
        **{k: head.get(k) for k in PINS},
        "mode": meta.get("mode") or head.get("run_kind"),
        "who": meta.get("who"),
        "label": head.get("label"),
        "duration_s": manifest.get("duration_s"),
        "bytes": path.stat().st_size,
    }


def _link(path: Path, stamp: str) -> Row:
    said: Row = {}
    for event in itertools.islice(_json_lines(path), LINK_HEAD):
        if event.get("kind") == "session":
            said.update({k: event.get(k) for k in ("machine", "git", "rig_sha")})
        elif event.get("kind") == "firmware":
            said["fw"] = event.get("fw")
    base = Path(f"{path}.raw")
    raw = eventlog.segments(base)
    last = eventlog.number(base, raw[-1].name) if raw else None
    return {
        "kind": "link",
        "name": path.name,
        "start": calendar.timegm(time.strptime(stamp, "%Y%m%d-%H%M%S")),  # (the name is UTC: deploy/hooks/launch.sh)
        "end": path.stat().st_mtime,
        **{k: said.get(k) for k in PINS},
        "bytes": path.stat().st_size + sum(f.stat().st_size for f in raw),
        "segments": len(raw),
        "gaps": 0 if last is None else last + 1 - len(raw),
    }


def _records(root: Path) -> Iterator[Row]:
    for path in sorted(root.rglob("*")):
        link = LINK.match(path.name)
        if not (link or path.name.endswith((tapename.SUFFIX, tapename.OLD_SUFFIX))) or not path.is_file():
            continue
        try:
            row = _link(path, link[1]) if link else _tape(path)
        except Exception as e:  # noqa: BLE001 (a torn or foreign file is listed with what was wrong: a catalogue that stops at it hides the rest)
            at = path.stat()
            row = {
                "kind": "link" if link else "tape",
                "name": path.name,
                "start": at.st_mtime,
                "end": at.st_mtime,
                "error": f"{type(e).__name__}: {e}",
            }
        yield {**row, "path": str(path), "rel": str(path.relative_to(root))}


def _epoch(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def _windows(root: Path) -> list[tuple[float, float, Row]]:
    found = []
    for w in _json_lines(root / "windows.jsonl"):
        start, _, end = str(w.get("utc", "")).partition("/")
        try:
            found.append((_epoch(start), _epoch(end or start), w))
        except ValueError:
            continue
    return found


def _note(row: Row, trials: dict[str, Row], windows: list[tuple[float, float, Row]]) -> Row:
    """`row` with what was written down about it: agentbench's line for the folder it lies in, else (a real machine's) the window it falls in."""
    if folder := next((p for p in Path(row["path"]).parts if p in trials), None):
        return {**row, **{k: trials[folder].get(k) for k in ("purpose", "who", "ball", "task")}}
    if not str(row.get("machine") or "").startswith("real"):
        return row
    w = next((w for start, end, w in windows if row["start"] <= end and row["end"] >= start), None)
    if w is None:
        return row
    return {
        **row,
        "window": w.get("window"),
        "purpose": w.get("purpose"),
        "ball": w.get("ball"),
        "who": row.get("who") or w.get("by"),
    }


def _where(in_roots: set[int]) -> str:
    return "both" if 0 in in_roots and len(in_roots) > 1 else "local" if 0 in in_roots else "offload"


def rows(roots: list[Path]) -> list[Row]:
    """Every record under `roots` (the state dir first, then its copies), oldest first, with what was noted about it. A record kept in two roots
    is one row (the first root's file), `where` both."""
    windows = [w for root in roots for w in _windows(root)]
    trials = {
        Path(str(t["path"])).name: t
        for root in roots
        for t in _json_lines(root / "agentbench" / "index.jsonl")
        if t.get("path")
    }
    found: dict[str, tuple[Row, set[int]]] = {}
    for i, root in enumerate(roots):
        for r in _records(root):
            found.setdefault(r["rel"], (r, set()))[1].add(i)
    hashes = storage.ledger(roots[0], roots[1] if len(roots) > 1 else None) if roots else {}
    out = [
        {**_note(r, trials, windows), "where": _where(at), "sha256": hashes.get(r["rel"])} for r, at in found.values()
    ]
    return sorted(out, key=lambda r: r["start"])


TEXT_IN = ("name", "label", "purpose", "ball", "window", "task")


def select(found: list[Row], a: argparse.Namespace) -> list[Row]:
    def said(r: Row, key: str) -> str:
        return str(r.get(key) or "").lower()

    tests = [  # one per flag given
        (a.commit, lambda r: a.commit in str(r.get("git") or "")),
        (a.fw, lambda r: r.get("fw") == a.fw),
        (a.machine, lambda r: said(r, "machine").startswith(a.machine)),
        (a.who, lambda r: a.who.lower() in said(r, "who")),
        (a.text, lambda r: any(a.text.lower() in said(r, k) for k in TEXT_IN)),
        (a.since, lambda r: r["end"] >= _epoch(a.since)),
    ]
    return [r for r in found if all(test(r) for flag, test in tests if flag is not None)]


def line(r: Row) -> str:
    cells = (
        time.strftime("%m-%d %H:%M:%S", time.localtime(r["start"])),
        r["kind"],
        r["name"],
        str(r.get("machine") or "-").split(":")[0],
        str(r.get("git") or "-").rsplit("-", 1)[-1][:12],
        str(r.get("fw") or "-"),
        str(r.get("where") or "-"),
        str(r.get("who") or "-"),
        str(r.get("ball") or "-")[:30],
        str(r.get("error") or r.get("purpose") or "")[:60],
    )
    return "  ".join(cells)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="python -m bench.catalog", description="every record kept on disk, by what it was a run of"
    )
    ap.add_argument(
        "--root",
        action="append",
        default=[],
        help="the state dir, then copies of it (default: the state dir and the offload disk's copy)",
    )
    ap.add_argument("--no-offload", action="store_true", help="do not read the offload disk")
    ap.add_argument("--commit")
    ap.add_argument("--fw", type=int)
    ap.add_argument("--machine", help="real | emu")
    ap.add_argument("--who")
    ap.add_argument("--text", help="in the name, label, purpose, ball, window or task")
    ap.add_argument("--since", help="YYYY-MM-DD[THH:MM], local time")
    ap.add_argument("--json", action="store_true", help="one JSON object a line, every field")
    a = ap.parse_args(argv)
    offload = None if a.no_offload else storage.offload_of(paths.state_dir())
    roots = [Path(x).expanduser() for x in a.root] or [
        paths.state_dir(),
        *([offload] if offload is not None and offload.is_dir() else []),
    ]
    found = select(rows(roots), a)
    for r in found:
        print(json.dumps(r) if a.json else line(r))
    if not found:
        # (the state dir is a copy only when it came back from one: then it has the mark)
        copies = [root for root in roots if root != paths.state_dir() or storage.complete_to(root)]
        since = None if a.since is None else _epoch(a.since)
        print("; ".join(["no record found", *(storage.not_held(root, since) for root in copies)]), file=sys.stderr)


if __name__ == "__main__":
    main()
