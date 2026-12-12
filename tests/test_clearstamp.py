"""The clearance tables' version (space/clearstamp.py VERSION, #352): the tables are signed with their inputs and VERSION, not with a
hash of their code (that threw the ~10-minute tables away on any edit in their import closure). This pins VERSION with a fingerprint of
that code: every repo module space/cleartables.py imports, transitively (source/closure.py), comments, docstrings and annotations out.
An edit there fails this until one of:
  - the tables change (a rule, a tolerance, the pair walk): bump VERSION, run `npm run clearance` (~10 min on felix), then pin the new pair;
  - they do not (a refactor, a constructor, a rename): pin the new fingerprint with VERSION unchanged, and say why in the commit.
The judge (#216) reads the version as a provenance term without importing the tables' code."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from source import provenance
from source.closure import code_fingerprint, imports
from space import clearstamp
from space.terms import CLEAR

SELECTED_BY = ("core/*.py", "source/*.py", "space/*.py")  # space/cleartables.py's import closure (43 files on 12-05)

ROOT = Path(__file__).resolve().parent.parent

# (VERSION, the closure's code fingerprint) when VERSION was last decided. 12-05: VERSION 1 is the version the tables were signed with
# beside the code hash (#352 drops the hash; the tables are the same: one rebuild for the signature's new formula); 12-05: space/tracked_platform.py Platform keeps its rig (#337, an attribute no computation reads) and ruff-format reflows: VERSION kept; 12-06: core/paths.py routines_dir (the routines store), read by no clearance code: VERSION kept; 12-07: twin/tessellation.py collision_stamp streams the GLB's hash (#410; the clearance tables never read the stamp) and the tree had drifted since the last pin (6444a262bd458849 at 2cd7248bf): VERSION kept.
# 12-07: space/clearance.py loads coal only inside build() (the tables are still made on coal's OBBRSS distances; the runtime holds none) and space/cleartables.py gains Tables.lane: the same tables, VERSION kept
# 12-07: ops split, phases 1-3 (hwc.ops delegates: core/{durable,proc,owner,paths}.py, host/jsonlog.py; the ops.json table in core/paths.py; source/provenance.py's parse of `git describe` is hwc's (#465); twin/tessellation.py stamp_problem and space/scene.py's refusal text (#467)): no computation changed: VERSION kept.
# 12-12: kin/crank.py gains CrankIK.newton_args (an accessor for a caller's own compiled loop) and core/paths.py imports its CLI inside main() (#482): no computation of the tables changed: VERSION kept.
PIN = (1, "babca62f5dc71c75")


def test_the_tables_are_versioned_with_the_code_that_makes_them():
    files = sorted(imports([clearstamp.ROOT]))
    got = (clearstamp.VERSION, code_fingerprint(files))
    assert got == PIN, (
        f"the clearance tables' code changed (closure of {clearstamp.ROOT}, {len(files)} files): {PIN} -> {got}. If the tables change, "
        "bump VERSION (space/clearstamp.py) and run `npm run clearance`; either way, pin (VERSION, fingerprint) in tests/test_clearstamp.py PIN"
    )


def test_the_judge_reads_the_version_and_the_margin():
    assert clearstamp.clearance_terms() == {"version": clearstamp.VERSION, "clear": CLEAR}


def test_the_judge_reads_the_term_from_the_registry():
    assert provenance.terms_now("clearance.npz") == clearstamp.clearance_terms()


def test_a_recorded_term_that_no_longer_holds_is_stale(tmp_path):
    """The broken variant: tables recorded under another version are refused; the same version is not."""
    path = tmp_path / "web" / "assets" / "provenance.json"
    terms = clearstamp.clearance_terms()
    provenance.record("clearance.npz", "space clearance", "npm run clearance", [clearstamp.ROOT], [], {**terms, "version": terms["version"] - 1}, path=path)
    assert provenance.stale("clearance.npz", None, terms, path) == ["term version"]
    provenance.record("clearance.npz", "space clearance", "npm run clearance", [clearstamp.ROOT], [], terms, path=path)
    assert provenance.stale("clearance.npz", None, terms, path) == []


def test_the_term_loads_no_collision_library():
    code = f"import sys; sys.path.insert(0, {str(ROOT)!r})\nfrom space import clearstamp\nclearstamp.clearance_terms()\nprint(int('coal' in sys.modules), int('numba' in sys.modules))"
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True, cwd=ROOT).stdout.split()
    assert out == ["0", "0"]
