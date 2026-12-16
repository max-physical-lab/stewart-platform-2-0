"""Where a recorded trial came from, in the trial's meta (what a run catalog indexes without parsing the body): the commit (and whether the tree was
dirty), the firmware id (None: no firmware in the run), the machine kind (`real` | `sim` | `emu` | `inproc`), the purpose (run name), the
session that owns it and when it started (UTC)."""

from __future__ import annotations

import datetime
import os
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def provenance(purpose: str, machine: str = "inproc", firmware: str | None = None) -> dict[str, Any]:
    """The provenance fields of a trial's meta, taken once per run."""
    dirty = _git("status", "--porcelain")
    return {
        "commit": _git("rev-parse", "HEAD"),
        "dirty": None if dirty is None else bool(dirty),
        "firmware": firmware,
        "machine": machine,
        "purpose": purpose,
        "owner": os.environ.get("CLAUDE_CODE_SESSION_ID", "")[:8] or None,
        "start_utc": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
    }
