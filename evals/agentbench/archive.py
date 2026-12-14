"""Every trial's record is kept (user rule 12-14: no machine run is wasted): the hub's state directory, the agent's transcript and report, one index line per trial."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .hub import ROOT, Reads
from .tasks import Case

KEPT = Path(
    os.environ.get("AGENTBENCH_KEPT") or Path.home() / "sp2-state" / "agentbench"
)  # every trial's record stays here (user rule 12-14: no machine run is wasted)


def keep(state_dir: Path, name: str) -> str:
    """A copy of the hub's state directory (hub.log, runs, link logs) that outlives it; its path."""
    dest = KEPT / f"{name}-{int(time.time())}"
    try:
        shutil.copytree(state_dir, dest)
    except OSError as e:
        return f"not kept: {e}"
    return str(dest)


def keep_runs(hub: Reads, names: list[str], name: str) -> str:
    """A real hub's own files stay on its host (`~/sp2-state/board/NAME/`); here the recordings the trial made, as the hub's `runs get` documents; the path."""
    dest = KEPT / f"{name}-{int(time.time())}"
    (dest / "runs").mkdir(parents=True, exist_ok=True)
    for n in names:
        (dest / "runs" / f"{n}.json").write_text(json.dumps(hub.cli("runs", "get", n)))
    return str(dest)


def commit_of(tree: Path) -> str:
    got = subprocess.run(["git", "-C", str(tree), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return got.stdout.strip() or "unknown"


def catalog(dest: str, case: Case, who: str, machine: str, out: dict, transcript: str = "", report: str = "") -> None:
    """Index the kept record (one line in KEPT/index.jsonl, the same in the record's own meta.json) by commit, task, seed, ball, machine kind and who ran (agent, oracle, null)."""
    where = Path(dest)
    if not where.is_dir():
        return
    row = {
        "at": int(time.time()),
        "commit": commit_of(ROOT),
        "task": case.task,
        "seed": case.seed,
        "ball": case.truth.get("ball"),
        "machine": machine,
        "who": who,
        "total": out.get("total"),
        "inconclusive": out.get("inconclusive"),
        "path": str(where),
    }
    for src, name in ((transcript, "transcript.jsonl"), (report, "report.json")):
        if src and Path(src).is_file():
            shutil.copy(src, where / name)
            row[name.split(".")[0]] = str(where / name)
    (where / "meta.json").write_text(json.dumps(row, indent=1))
    with (KEPT / "index.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
