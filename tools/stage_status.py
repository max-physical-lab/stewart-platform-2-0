"""A stage's status file: the record of one pipeline run or one `exec` job and each of its stages, rewritten atomically every tick by
tools/stages.py (design/out/stages/<pipeline>/status.json, design/out/stages/jobs/<job>/status.json). Read by tools/jobreg.py's jobs table,
tools/jobrec.py (resume) and estimates/estimate_history.py (backfill).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from core import durable
from jobreg import _now  # beside this file: tools/ is not a package (tools/stages.py puts it on the path)
from estimates import estimate_history

ROOT = Path(__file__).resolve().parent.parent


def provenance(cwd: Path = ROOT) -> dict:
    """The commit of the tree a job runs in: not this file's, which tools/lane.sh may have taken from the main checkout (#887)."""

    def git(*a):
        return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True).stdout.strip()

    return {"commit": git("rev-parse", "--short", "HEAD"), "dirty": bool(git("status", "--porcelain"))}


class Status:
    def __init__(self, name: str, cmds: list[str], out: Path, cwd: Path = ROOT):
        self.path = out / "status.json"
        self.data = {
            "name": name,
            "pid": os.getpid(),
            "state": "running",
            "started": _now(),
            "under_test": estimate_history.in_test_run(),  # read by the backfill: a test's own stage is not history (#320)
            **provenance(cwd),
            "stages": [
                {"n": i + 1, "cmd": c, "state": "pending", "log": f"{i + 1:02d}-{_slug(c)}.log"}
                for i, c in enumerate(cmds)
            ],
        }

    def save(self) -> None:
        self.data["heartbeat"] = (
            _now()
        )  # (the jobs table reads its age: a runner whose tick stopped is not making progress)
        _write_status(self.path, self.data)


def _write_status(path: Path, data: dict) -> None:
    durable.replace_file(path, json.dumps(data, indent=1).encode(), fullsync=False)  # (a reader never sees half of it)


def _slug(cmd: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in cmd.replace("uv run python -m ", "").replace("npm run ", ""))[
        :40
    ].strip("-")
