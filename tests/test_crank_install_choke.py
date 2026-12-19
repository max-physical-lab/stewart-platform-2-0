"""The platform thaws the trim freeze only when installing a drive or trial."""

from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "host"

THAW_CALLS = {("host/served/reallive.py", "drive"), ("host/served/realmodes.py", "install_trial")}
PLATFORM_DRIVE_CALLERS = {
    ("host/served/realscripts.py", "start"),
    ("host/served/realmove.py", "start"),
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


def test_the_platform_thaws_only_at_its_install_points():
    assert _calls({"thaw_if_no_stop"}) == THAW_CALLS
    assert _calls({"drive"}) & PLATFORM_DRIVE_CALLERS == PLATFORM_DRIVE_CALLERS
