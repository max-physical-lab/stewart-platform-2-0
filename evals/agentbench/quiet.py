"""The graders' replays on a machine that is not the user's laptop: a separate jobdesk task (a fresh hub on whatever node the queue gives), read back with `jobdesk wait`.

The agent's own runs stay on the hub it used; only the grader's measurement, which a loaded host spoils, moves."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from typing import Any

from .hub import ROOT, Reads
from .tasks import Case

PORT = 8890  # (the replay hub's port on its node: one of these at a time per node; not --alone: the queue is never empty, and the healthy-replay filter is what guards against load)


def _queued(why: str, replay_args: str) -> float | None:
    """The median a queued `replay` task prints (None when it printed none: the node was no better, a score to take again)."""
    cmd = f"sh tools/bootstrap.sh >/dev/null 2>&1; uv run python -m evals.agentbench replay {replay_args} --port {PORT} | tail -1"
    sub = subprocess.run(
        ["jobdesk", "submit", "--why", why, "-c", "2", "-m", "2", "--", "sh", "-c", cmd],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    found = re.search(r"task (\d+)", sub.stdout + sub.stderr)
    if not found:
        return None
    done = subprocess.run(["jobdesk", "wait", found.group(1)], cwd=ROOT, capture_output=True, text=True)
    line = re.search(r"REPLAY (\{.*\})", done.stdout + done.stderr)
    return json.loads(line.group(1)).get("median") if line else None


def replay_on_quiet_node(hub: Reads, case: Case, f1: float, seed: int) -> float | None:
    """The median worst tracking error of healthy replays of the limit task's `f1`."""
    return _queued(
        f"agentbench limit seed {seed}: replays of f1 {f1} on a quiet node (grading)", f"limit --seed {seed} --f1 {f1}"
    )


def replay_tour_on_quiet_node(hub: Reads, points: list[dict[str, Any]], seed: int) -> float | None:
    """The median worst tracking error of healthy replays of the tour task's agent-built points table."""
    return _queued(
        f"agentbench tour seed {seed}: replays of the agent's tour on a quiet node (grading)",
        f"tour --seed {seed} --points {shlex.quote(json.dumps(points))}",
    )
