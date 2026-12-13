"""The clearance tables' version and provenance terms (#216, #352).

The tables (web/assets/clearance.npz) are signed with their inputs and VERSION, not with a hash of the code that makes them: a code hash
threw the ~10-minute tables away on any edit in their import closure, a comment or a constructor that computes nothing new (#352, the
#336 pattern). tests/test_clearstamp.py pins (VERSION, what the build computes on a small scene), so an edit that changes the results
fails until its author bumps VERSION (the tables change: `npm run clearance`) and re-pins; any other edit passes (#752). The freshness judge
(source/assetsfresh.py through source/provenance.py TERMS) reads the terms here without importing the tables' code (no coal, no numba).
"""

from __future__ import annotations

from space.terms import CLEAR

ROOT = "space/cleartables.py"
# 2: the signature reads the rig as core/rig.py physics does (#948): tables signed at 1 are refused by it, so the judge must too.
VERSION = 2  # the tables' rules: space/cleartables.py signs the tables with it (a change re-derives them); SEARCH does not read it, so a change that moves the motion space bumps SEARCH too


def clearance_terms(margin: float = CLEAR) -> dict:
    """{version, clear}: the tables' rules version and the margin they are built at (space/__main__.py records them; the judge compares
    them now)."""
    return {"version": VERSION, "clear": margin}
