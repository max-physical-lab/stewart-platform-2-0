"""The score per axis (correctness, calls, bytes, failed calls, wall time, rule violations): one implementation for an index row, the backfill of old rows and the summary.

`uv run python -m evals.agentbench.axes [TASK] [--machine emu|real] [--by-commit] [--include-late] [--backfill]`: per task and machine, n and mean (min-max) of every axis over the agent trials in the index
(inconclusive ones left out, and the late ones: a trial whose recording says its host loop ran late, `tracking.loop.valid` false, measured the loaded computer; `--include-late` keeps them)."""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path

from .archive import KEPT
from .score import COUNTS, axes
from .tasks import IDEAL
from .usage import measure

AXES = ("correct", "calls_pts", "bytes_pts", "failed_pts", *COUNTS)


def read_index(path: Path | None = None) -> list[dict]:
    return [json.loads(line) for line in (path or KEPT / "index.jsonl").read_text().splitlines() if line.strip()]


def backfill(path: Path | None = None) -> int:
    """Give the agent rows that have a kept transcript but no axes their axes (measured again from the transcript); the number of rows filled."""
    index = path or KEPT / "index.jsonl"
    rows, filled = read_index(index), 0
    for row in rows:
        tr = row.get("transcript")
        if row.get("who") == "agent" and "axes" not in row and tr and Path(tr).is_file() and row.get("total") is not None:
            ideal = IDEAL["recover:busy" if row["task"] == "recover" else row["task"]]
            row["axes"], filled = {**axes(row["total"], measure(tr), ideal=ideal), "backfilled": True}, filled + 1
    index.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return filled


def ran_late(row: dict) -> bool:
    """The trial's own recordings (the kept `runs/*.json`) say the host loop ran late (`meta.tracking.loop.valid` false): its numbers are the loaded computer's, so it does not count."""
    for f in Path(row.get("path") or "/nonexistent").glob("runs/*.json"):
        try:
            loop = json.loads(f.read_text())["meta"]["tracking"]["loop"]
        except (OSError, ValueError, KeyError, TypeError):
            continue  # (the index of runs, or a recording without a loop record: no verdict)
        if isinstance(loop, dict) and loop.get("valid") is False:
            return True
    return False


def summary(rows: list[dict], task: str | None = None, machine: str | None = None, by_commit: bool = False, include_late: bool = False) -> dict:
    """{(task, machine): {"n": trials, axis: (mean, min, max)}} over the agent rows with axes and a conclusive score; `by_commit`: one group per tree commit, key (task, machine, commit)."""
    groups: dict[tuple[str | None, ...], list[dict]] = {}
    late: Counter[tuple[str | None, ...]] = Counter()
    for r in rows:
        if r.get("who") == "agent" and r.get("axes") and not r.get("inconclusive") and task in (None, r["task"]) and machine in (None, r["machine"]):
            if not include_late and ran_late(r):
                late[(r["task"], r["machine"], *([r.get("commit")] if by_commit else []))] += 1
                continue
            groups.setdefault((r["task"], r["machine"], *([r.get("commit")] if by_commit else [])), []).append({"total": r["total"], **r["axes"]})
    out: dict = {}
    for key in sorted(late.keys() - groups.keys(), key=str):
        out[key] = {"n": 0, "late": late[key], **{a: None for a in ("total", *AXES)}}
    for key, g in groups.items():
        out[key] = {"n": len(g), "late": late[key]}
        for a in ("total", *AXES):
            v = [x[a] for x in g if x.get(a) is not None]
            out[key][a] = (round(statistics.mean(v), 1), min(v), max(v)) if v else None
    return out


def main() -> None:
    ap = argparse.ArgumentParser(prog="evals.agentbench.axes")
    ap.add_argument("task", nargs="?")
    ap.add_argument("--machine")
    ap.add_argument("--by-commit", action="store_true", help="one line per tree commit: compare interface versions")
    ap.add_argument("--include-late", action="store_true", help="count the trials whose host loop ran late too")
    ap.add_argument("--backfill", action="store_true")
    ns = ap.parse_args()
    if ns.backfill:
        print(f"backfilled {backfill()} rows")
    for key, g in sorted(summary(read_index(), ns.task, ns.machine, ns.by_commit, ns.include_late).items(), key=str):
        task, label = key[0], "/".join(key[1:])
        cells = "  ".join(f"{a} {g[a][0]} ({g[a][1]}-{g[a][2]})" for a in ("total", *AXES) if g[a])
        print(f"{task}/{label} n={g['n']}{f' (+{g['late']} late, left out)' if g['late'] else ''}  {cells}")


if __name__ == "__main__":
    main()
