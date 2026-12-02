"""The clearance tables' provenance terms (#216): the code that makes them, as space/cleartables.py's own signature hashes it (its code():
the syntax-tree fingerprint of its import closure), computed without importing it (no coal, no numba), so the freshness judge
(source/assetsfresh.py through source/provenance.py TERMS) refuses tables whose code changed, as space/cleartables.py require would.
Kept outside that closure, so a change here leaves the tables as they are."""

from __future__ import annotations

from source import closure
from space.terms import CLEAR

ROOT = "space/cleartables.py"


def clearance_terms(margin: float = CLEAR) -> dict:
    """{code, clear}: the closure's code fingerprint and the margin the tables are built at (space/__main__.py records them; the judge
    compares them now)."""
    return {"code": closure.code_fingerprint(sorted(closure.imports([ROOT]))), "clear": margin}
