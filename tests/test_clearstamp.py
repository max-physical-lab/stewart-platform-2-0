"""#216: the clearance tables' provenance term is the code their signature hashes, so the freshness judge refuses tables whose code
changed (space/cleartables.py require refuses them at runtime), without the judge importing the tables' code."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from source import provenance
from space import cleartables, clearstamp
from space.terms import CLEAR

ROOT = Path(__file__).resolve().parent.parent


def test_the_term_is_the_code_the_tables_signature_hashes():
    assert clearstamp.clearance_terms()["code"] == cleartables.code()
    assert clearstamp.clearance_terms()["clear"] == CLEAR


def test_the_judge_reads_the_term_from_the_registry():
    assert provenance.terms_now("clearance.npz") == clearstamp.clearance_terms()


def test_a_recorded_term_that_no_longer_holds_is_stale(tmp_path):
    path = tmp_path / "web" / "assets" / "provenance.json"
    provenance.record("clearance.npz", "space clearance", "npm run clearance", [clearstamp.ROOT], [], {"code": "0" * 16, "clear": CLEAR}, path=path)
    assert provenance.stale("clearance.npz", None, clearstamp.clearance_terms(), path) == ["term code"]


def test_the_term_loads_no_collision_library():
    code = f"import sys; sys.path.insert(0, {str(ROOT)!r})\nfrom space import clearstamp\nclearstamp.clearance_terms()\nprint(int('coal' in sys.modules), int('numba' in sys.modules))"
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True, cwd=ROOT).stdout.split()
    assert out == ["0", "0"]
