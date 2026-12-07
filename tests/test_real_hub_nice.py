"""The real hub (com.stewart2.real) is never demoted by lanewatch: the watchdog's tree is the lane jobs' (`/tmp/sp2-run-` in the command
line), and the hub's command line has none of it. The hub's plist runs at an explicit Nice 0 and ProcessType Interactive."""

from __future__ import annotations

import plistlib
import re
from pathlib import Path

from tests.lane_harness import run_marker

ROOT = Path(__file__).resolve().parent.parent
WATCH = ROOT / "tools" / "lanewatch.sh"
PLIST = ROOT / "deploy" / "launchd" / "com.stewart2.real.plist.in"


def _plist() -> dict:
    # the template has @HOME@/@SVC@ placeholders inside strings only: it parses as is
    return plistlib.loads(PLIST.read_bytes())


def test_the_watchdog_demotes_only_lane_job_trees():
    text = WATCH.read_text()
    assert re.search(r"\. \"\$\(dirname \"\$0\"\)/lane-lib\.sh\"", text) and "match=${SP2_LANEWATCH_MATCH:-$run_marker|" in text, (
        "the watchdog's tree is no longer the run worktrees' processes (tools/lane-lib.sh run_marker)"
    )


def test_the_real_hub_command_line_is_not_a_lane_job():
    args = " ".join(_plist()["ProgramArguments"])
    assert run_marker() not in args, args  # so lanewatch's tree never holds the hub


def test_the_real_hub_runs_at_nice_zero_and_interactive():
    d = _plist()
    assert d.get("Nice") == 0, d.get("Nice")  # explicit: the hub must never inherit a caller's nice (the retired legs daemon ran at 5)
    assert d.get("ProcessType") == "Interactive", d.get("ProcessType")
