"""Line 6 of the daily report (Boss, 12-17): the open rewrites in docs/parity/*.json (CLAUDE.md rule 11). Per file: its switch, the days since the
file was first committed, the lines of the old implementation still in the tree (the old files of its items, and `old_paths` when a schema has
it), and the items not mapped on the new side (status open, or no new side, or no test)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from tools.dailymeasure import nm

PARITY = Path("docs") / "parity"
SCHEMAS = ("parity/1", "parity/2")


def old_files(spec: dict[str, Any]) -> list[str]:
    """The old implementation's files: each item's old side, plus `old_paths` when the schema lists them."""
    files = [i["old"]["file"] for i in spec["items"] if i.get("old")]
    files += list(spec.get("old_paths", []))
    return sorted(set(files))


def unmapped(spec: dict[str, Any]) -> list[str]:
    """The keys of the items with no mapping on the new side: status open, or no new side, or no test."""
    return [i["key"] for i in spec["items"] if i.get("status") == "open" or not i.get("new") or not i.get("test")]


def days_open(root: Path, rel: str, now: datetime) -> int | None:
    """Whole days since the file's first commit; None when git does not know the file (a file not yet committed)."""
    proc = subprocess.run(
        ["git", "-C", str(root), "log", "--diff-filter=A", "--format=%ct", "--", rel],
        capture_output=True,
        text=True,
        timeout=60,
    )
    stamps = [int(x) for x in proc.stdout.split() if x.isdigit()]
    if proc.returncode != 0 or not stamps:
        return None
    return int((now.timestamp() - min(stamps)) // 86400)


def one(root: Path, path: Path, now: datetime) -> dict[str, Any]:
    """One file's row; a file the format does not describe is a row with its error, not a silent 0."""
    try:
        spec = json.loads(path.read_text())
        if spec.get("schema") not in SCHEMAS:
            raise ValueError(f"unknown schema {spec.get('schema')!r}")
        lines = sum(len((root / rel).read_text().splitlines()) for rel in old_files(spec) if (root / rel).is_file())
        return {
            "name": path.stem,
            "switch": spec.get("switch"),
            "days_open": days_open(root, path.relative_to(root).as_posix(), now),
            "old_lines": lines,
            "unmapped": unmapped(spec),
            "items": len(spec["items"]),
        }
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"name": path.stem, "error": f"{type(e).__name__}: {e}"}


def migrations(root: Path, now: datetime) -> list[dict[str, Any]] | str:
    """6: every docs/parity/*.json of the checkout, one row each."""
    files = sorted((root / PARITY).glob("*.json"))
    if not files:
        return nm(f"no {PARITY.as_posix()}/*.json in {root}")
    return [one(root, f, now) for f in files]


def line(rows: list[dict[str, Any]] | str) -> list[str]:
    """6: one short clause per migration: switch, days open, old lines left, items not mapped on the new side."""
    if isinstance(rows, str):
        return [f"B Migrations (docs/parity): {rows}"]
    clauses = []
    for r in rows:
        if "error" in r:
            clauses.append(f"{r['name']}: not measured: {r['error']}")
            continue
        days = "days open not measured" if r["days_open"] is None else f"open {r['days_open']} d"
        names = f" ({', '.join(r['unmapped'][:4])}{'…' if len(r['unmapped']) > 4 else ''})" if r["unmapped"] else ""
        clauses.append(
            f"{r['name']} {r['switch']}, {days}, old lines left {r['old_lines']:,}, "
            f"not mapped on the new side {len(r['unmapped'])} of {r['items']}{names}"
        )
    return ["B Migrations (docs/parity): " + "; ".join(clauses)]


def _git(root: Path, *args: str) -> str | None:
    """The stdout of one git command in the checkout; None when git fails (the caller names what it could not read)."""
    proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)
    return proc.stdout if proc.returncode == 0 else None


def _tree_at(root: Path, rev: str) -> set[str] | str:
    """Every path in the checkout's tree at a commit; an nm when git cannot list it."""
    listing = _git(root, "ls-tree", "-r", "-z", "--name-only", rev)
    if listing is None:
        return nm(f"git could not list the tree at {rev[:9]}")
    return {n for n in listing.split("\0") if n}


def _old_paths_at(root: Path, rev: str, rel: str) -> list[str]:
    """The old_paths of one parity file at a commit; ValueError when the file does not read as a parity file."""
    spec = json.loads(_git(root, "show", f"{rev}:{rel}") or "")
    paths = spec.get("old_paths", [])
    if spec.get("schema") not in SCHEMAS or not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ValueError(rel)
    return paths


def old_paths_open(root: Path, before: float) -> int | str:
    """The open old_paths at the instant `before` (epoch seconds): the cost-of-change block's fourth number.
    Each old_paths entry of the docs/parity/*.json at the checkout's last commit before that instant counts while
    that commit's tree still holds the file."""
    rev = (_git(root, "rev-list", "-1", f"--before=@{int(before)}", "HEAD") or "").strip()
    if not rev:
        return nm("no commit of the checkout before this day ended")
    names = _tree_at(root, rev)
    if isinstance(names, str):
        return names
    parity_dir = PARITY.as_posix()
    parity = sorted(n for n in names if PurePosixPath(n).parent.as_posix() == parity_dir and n.endswith(".json"))
    if not parity:
        return nm(f"no {parity_dir}/*.json at {rev[:9]}")
    total = 0
    for rel in parity:
        try:
            paths = _old_paths_at(root, rev, rel)
        except (ValueError, AttributeError):
            return nm(f"{rel} at {rev[:9]} does not read as a parity file")
        total += sum(p in names for p in paths)
    return total
