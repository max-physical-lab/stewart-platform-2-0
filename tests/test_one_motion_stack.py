"""P1.14b2: one motion stack. The user's rule is exactly one implementation: one min-jerk profile (host/minjerk.py), one set of rig limits
(host/rigdata.py), and crankrig is only the rig's map and its data. The crankrig part is strict-xfail until its verbs and loop move onto
host.server's one verb set and realrun's one tick (each step removes a `defined` name from the list below)."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROD_DIRS = ("host", "ident", "vision", "bench", "tools")
LIMIT_NAMES = {"HOLD_ERR", "RAMP_ERR", "TH_MIN", "TH_MAX", "MOVE_PEAK_MAX", "RUN_PEAK", "TRIM_PEAK", "TRAJ_TH_MAX", "TRAJ_START_TOL",
               "TRAJ_DT", "TRAJ_MIN_N", "EASE"}


def _module_level_defs(names, where=None):
    """{name: [files]} of module-level definitions (def, class, or an assignment) of `names`, in production code."""
    found = {}
    for d in PROD_DIRS:
        for f in (ROOT / d).rglob("*.py"):
            if "fixtures" in f.parts or (where and not str(f.relative_to(ROOT)).startswith(where)):
                continue
            for node in ast.parse(f.read_text()).body:
                ns = [node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else []
                if isinstance(node, ast.Assign):
                    ns = [e.id for t in node.targets for e in (t.elts if isinstance(t, ast.Tuple) else [t]) if isinstance(e, ast.Name)]
                for n in ns:
                    if n in names:
                        found.setdefault(n, []).append(str(f.relative_to(ROOT)))
    return found


@pytest.mark.xfail(strict=True, reason="open: host/plan.py keeps its copy (a closure file: the single definition waits for the stamp day, and the real path imports host/minjerk.py)")
def test_min_jerk_is_defined_once():
    found = _module_level_defs({"min_jerk", "minjerk"})
    assert found == {"min_jerk": ["host/minjerk.py"]}, found


def test_the_limits_are_defined_once_in_rigdata():
    found = _module_level_defs(LIMIT_NAMES)
    assert found == {n: ["host/rigdata.py"] for n in LIMIT_NAMES}, found


@pytest.mark.xfail(strict=True, reason="P1.14b2 open: crankrig still has its verbs (verbs.py), its loop (loop.py, looptime.py) and its Engine")
def test_crankrig_defines_no_verb_loop_planner_or_limit():
    hits = []
    for f in (ROOT / "host" / "crankrig").glob("*.py"):
        for node in ast.parse(f.read_text()).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
                hits.append(f"{f.name}:{node.name}")
    assert hits == [], hits
