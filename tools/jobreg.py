"""The machine's registry of running jobs (/tmp/sp2-jobs/<pid>.json), written by tools/stages.py: from any checkout or
snapshot, to notice the same job running twice (two `npm run assets` ran 13 hours each on felix before anyone saw)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

REG = Path("/tmp/sp2-jobs")


def _now() -> float:
    return round(time.time(), 1)


def live_jobs() -> list[dict]:
    """The registered jobs whose runner is alive (a dead one's record is removed)."""
    jobs = []
    for f in sorted(REG.glob("*.json")) if REG.is_dir() else []:
        try:
            j = json.loads(f.read_text())
            os.kill(j["pid"], 0)
            jobs.append(j)
        except (OSError, ValueError, KeyError):
            f.unlink(missing_ok=True)
    return jobs


def register(name: str, ident: str, out: Path, cwd: Path, prov: dict) -> Path:
    REG.mkdir(parents=True, exist_ok=True)
    f = REG / f"{os.getpid()}.json"
    f.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "name": name,
                "cmd": ident,
                "cwd": str(cwd),
                "status": str(out / "status.json"),
                "started": _now(),
                **prov,
            }
        )
    )
    return f


def same_tree(job: dict, cwd: Path, prov: dict) -> bool:
    """Does a running job work on the tree at `cwd` (`prov`)? The same commit, and the same folder or both trees clean (#887)."""
    return job.get("commit") == prov["commit"] and (
        job.get("cwd") == str(cwd) or not (prov["dirty"] or job.get("dirty"))
    )


def duplicates(ident: str) -> list[dict]:
    return [j for j in live_jobs() if j["cmd"] == ident and j["pid"] != os.getpid()]
