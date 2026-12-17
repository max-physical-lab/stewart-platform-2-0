"""Line 7 of the daily report (Boss, 12-17): the skips of the last 24 h, read from the jobdesk task outputs (output/<token>.log.gz): test skips from
the pytest summary (`N passed, M skipped in Ts`), and lint steps reported as skipped (`lint: <step> skipped: <why>`). Nothing is declared yet, so
every skip counts as undeclared; the target is 0."""

from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import Any

ANSI = re.compile(r"\x1b\[[0-9;]*m")
SKIPPED = re.compile(r"\b(\d+) skipped\b")
LINT_SKIPPED = re.compile(r"^lint: (\S+) skipped\b", re.M)


def skip_count(text: str) -> int:
    """The test skips a task's output reports: the largest `N skipped` on a pytest summary line (one with a passed, failed or error count and `in`)."""
    n = 0
    for line in ANSI.sub("", text).splitlines():
        if " skipped" in line and " in " in line and any(w in line for w in ("passed", "failed", "error")):
            if m := SKIPPED.search(line):
                n = max(n, int(m.group(1)))
    return n


def lint_skipped(text: str) -> list[str]:
    """The lint steps the output reports as skipped, by step name."""
    return LINT_SKIPPED.findall(ANSI.sub("", text))


def skips(rows: list[dict[str, Any]], out_dir: Path, since: float) -> dict[str, Any]:
    """The skips of the ledger rows that finished at or after `since` (epoch seconds). A row whose output is missing or unreadable is counted
    in `unread`, not as a clean run."""
    ran = [r for r in rows if float(r.get("at", 0)) >= since and r.get("token")]
    read, unread, lanes, lint = 0, 0, [], []
    for r in ran:
        path = out_dir / f"{r['token']}.log.gz"
        try:
            with gzip.open(path, "rt", errors="replace") as f:
                text = f.read()
        except OSError:
            unread += 1
            continue
        read += 1
        if n := skip_count(text):
            lanes.append({"why": r.get("why", "?"), "node": r.get("where", "?"), "skipped": n})
        lint += [f"{step} on {r.get('where', '?')}" for step in lint_skipped(text)]
    return {
        "jobs": len(ran),
        "read": read,
        "unread": unread,
        "test_skips": sum(x["skipped"] for x in lanes),
        "lanes": lanes,
        "lint_skipped": lint,
    }


def line(d: dict[str, Any] | str) -> list[str]:
    """7: the test skips with the lanes they came from, the lint steps skipped, and what could not be read."""
    if isinstance(d, str):
        return [f"C Skips, 24 h: {d}"]
    lanes = "; ".join(f"{x['why'][:60]} on {x['node']} ({x['skipped']})" for x in d["lanes"][:6])
    lanes = f": {lanes}" if lanes else ""
    lint = f"; lint steps skipped {len(d['lint_skipped'])}" + (
        f" ({', '.join(d['lint_skipped'][:4])})" if d["lint_skipped"] else ""
    )
    unread = f"; {d['unread']} output(s) unread" if d["unread"] else ""
    return [
        f"C Skips, 24 h: test skips {d['test_skips']} in {len(d['lanes'])} of {d['read']} read task outputs{lanes}{lint}{unread}; "
        "target 0 undeclared"
    ]
