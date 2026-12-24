"""Python never thaws (or freezes) the trim: the daemon owns the freeze (#1678); a drive or trial's install writes no freeze."""

from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SELECTED_BY = ("host/*.py",)
HOST = ROOT / "host"

PLATFORM_DRIVE_CALLERS = {
    ("host/served/realscripts.py", "start"),
    ("host/served/realmove.py", "_install"),
    ("host/session/streamverb.py", "stream"),
}


def _calls(attr_names: set[str]) -> set[tuple[str, str]]:
    """(file, enclosing function) of every call of an attribute named in `attr_names`, in every module under host/."""
    found: set[tuple[str, str]] = set()
    for path in HOST.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in attr_names:
                    found.add((str(path.relative_to(ROOT)), fn.name))
    return found


def test_python_never_writes_the_trim_freeze():
    assert _calls({"thaw_if_no_stop", "thaw"}) == set()
    assert _calls({"drive"}) & PLATFORM_DRIVE_CALLERS == PLATFORM_DRIVE_CALLERS
