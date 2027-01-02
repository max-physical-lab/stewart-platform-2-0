"""The Stewart's Move jobs' journal (hwc.serve.machine.jobs): <state>/jobs.jsonl in the hub's state directory (core/paths.py), the commit
this hub runs, and what an end pose is judged by (host/served/realmove.py `ended`: a Go's mm and deg from the target, a park's hold on each
axis)."""

from __future__ import annotations

from pathlib import Path

from core import paths
from hwc.serve.machine import jobs
from host.base.buildid import BUILD
from host.base.rigdata import PARK_TOL
from host.base.tracking import MOVE_TOL_DEG, MOVE_TOL_MM

FILE = "jobs.jsonl"


class Journal(jobs.Journal):
    def __init__(self, path: Path | None = None):
        super().__init__(
            path or (lambda: paths.state_dir() / FILE),  # (read when first needed)
            git=BUILD,
            tol=lambda go: PARK_TOL if go.park else (MOVE_TOL_MM, MOVE_TOL_DEG),
            lost="where the plate stopped is not known",
        )
