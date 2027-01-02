"""The commit this host runs (the deploy's check that it took). Its own module: the frames read it without loading the rest of the host."""

from __future__ import annotations

from pathlib import Path

from hwc.ops.describe import git_head


BUILD = git_head(Path(__file__).resolve().parent)  # None outside git
