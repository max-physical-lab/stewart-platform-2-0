"""The index of trials: reading it, giving the old rows their axes (`backfill`), and the late rule. The summary is report.py (success and cost, apart)."""

from __future__ import annotations

import json
from pathlib import Path

from .archive import KEPT
from .score import axes
from .tasks import IDEAL
from .usage import measure


def read_index(path: Path | None = None) -> list[dict]:
    return [json.loads(line) for line in (path or KEPT / "index.jsonl").read_text().splitlines() if line.strip()]


def _rebreak(row: dict) -> int:
    """Set the agent row's rule-break count to what the current rules (rules.py) make of its kept transcript (#1205); 1 when it changed."""
    tr = row.get("transcript")
    if row.get("who") != "agent" or not row.get("axes") or not tr or not Path(tr).is_file():
        return 0
    v = measure(tr)["violations"]
    changed = row["axes"].get("violations") != v
    row["axes"]["violations"] = v
    return int(changed)


def backfill(path: Path | None = None) -> int:
    """Give the agent rows that have a kept transcript but no axes (or no output tokens) what is missing, and every row the rule-break count of the current rules, measured again from the transcript; the number of rows filled."""
    index = path or KEPT / "index.jsonl"
    rows, filled = read_index(index), 0
    for row in rows:
        tr = row.get("transcript")
        filled += _rebreak(row)
        if (
            row.get("who") == "agent"
            and row.get("axes")
            and "out_tokens" not in row["axes"]
            and tr
            and Path(tr).is_file()
        ):
            row["axes"]["out_tokens"], filled = measure(tr).get("out_tokens"), filled + 1
        elif (
            row.get("who") == "agent"
            and "axes" not in row
            and tr
            and Path(tr).is_file()
            and row.get("total") is not None
        ):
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
