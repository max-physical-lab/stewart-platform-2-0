"""The real hub's plist (com.stewart2.real) runs it at an explicit Nice 0 and ProcessType Interactive."""

from __future__ import annotations

import plistlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLIST = ROOT / "deploy" / "launchd" / "com.stewart2.real.plist.in"


def _plist() -> dict:
    # the template has @HOME@/@SVC@ placeholders inside strings only: it parses as is
    return plistlib.loads(PLIST.read_bytes())


def test_the_real_hub_runs_at_nice_zero_and_interactive():
    d = _plist()
    assert d.get("Nice") == 0, d.get(
        "Nice"
    )  # explicit: the hub must never inherit a caller's nice (the retired legs daemon ran at 5)
    assert d.get("ProcessType") == "Interactive", d.get("ProcessType")
