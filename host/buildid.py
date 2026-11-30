"""The commit this host runs (the deploy's check that it took). Its own module: the frames read it without loading the rest of the host."""

from __future__ import annotations

import subprocess
from pathlib import Path


def _build() -> str | None:
    """The commit this host runs (a deploy's check that it took), None outside git."""
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent,
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


BUILD = _build()
