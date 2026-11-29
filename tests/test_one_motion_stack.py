"""P1.14b2: one motion stack. The user's rule is exactly one implementation: one min-jerk profile (host/minjerk.py), one set of rig limits
(host/rigdata.py), and crankrig is only the rig's map and its data (the package is gone: P1.14b2 step 5).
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


def test_the_crankrig_package_is_gone_its_modules_are_the_one_stack():
    """P1.14b2 step 5: host/crankrig is gone. Its parts are the one stack's: the rig's map (host/rigmap.py, host/rigdata.py), the planner's
    checks (host/crankplan.py), the refusal (host/refused.py), the Host mode (host/crankmode.py), the run (host/crankrun.py), the ladder
    (host/crankrecover.py) and the verbs (host/crankverbs.py)."""
    assert not (ROOT / "host" / "crankrig").exists()
    for f in ("crankmode", "crankplan", "crankrun", "crankrecover", "crankverbs", "refused", "rigmap", "rigdata"):
        assert (ROOT / "host" / f"{f}.py").exists(), f
