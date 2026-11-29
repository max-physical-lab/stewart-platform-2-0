"""P1.14b2 structural acceptance, counted by role (not by file name): each role has exactly one implementation in host/. A role whose second
implementation is still in the repo is a strict xfail with its reason, so the open list is visible here and each step removes one."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _defs(kind: str, names: set[str]) -> list[str]:
    """Where `names` are defined in host/ (class or def at module level or as a method; module-level constants by assignment)."""
    found = []
    for f in sorted((ROOT / "host").rglob("*.py")):
        if "__pycache__" in f.parts:
            continue
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if kind == "def" and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in names:
                found.append(f"{f.relative_to(ROOT)}:{node.name}")
            if kind == "assign" and isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id in names:
                        found.append(f"{f.relative_to(ROOT)}:{t.id}")
    return found


def test_refused_is_one_class():
    assert _defs("def", {"Refused"}) == ["host/refused.py:Refused"]


def test_enable_timeout_is_one_constant():
    assert _defs("assign", {"ENABLE_TIMEOUT"}) == ["host/rigdata.py:ENABLE_TIMEOUT"]


def test_the_stream_filter_is_one_class():
    assert _defs("def", {"StreamFilter"}) == ["host/setpoint.py:StreamFilter"]


def test_the_ladder_is_one_module():
    assert _defs("def", {"begin", "step"}) and all(p.startswith("host/recover.py") for p in _defs("def", {"_qok"}))


@pytest.mark.xfail(strict=True, reason="open: host/minjerk.py and host/plan.py both define min_jerk (X69: the stamp-day move of plan.py)")
def test_min_jerk_is_defined_once():
    assert len(_defs("def", {"min_jerk"})) == 1


@pytest.mark.xfail(strict=True, reason="open: one engine: host/host.py Host (a closure file) and host/rigengine.py Engine")
def test_one_engine():
    assert len(_defs("def", {"Host", "Engine"})) == 1


@pytest.mark.xfail(strict=True, reason="open: one move planner: host/plan.py plan_move (closure) and rigengine's start_ramp")
def test_one_move_planner():
    assert len(_defs("def", {"plan_move", "start_ramp"})) == 1


def test_one_script_runner():
    assert len(_defs("def", {"ScriptRun", "Run"})) == 1


def test_one_power_handler():
    """The verb table's power dispatches to one module-level function (host/powerverb.py). The backends are named for what they do
    (Session.drive_power, rigverbs.crank_power) and the machines' own methods named power are the machine interface, not the verb."""
    found = []
    for f in sorted((ROOT / "host").rglob("*.py")):
        if "__pycache__" not in f.parts:
            found += [f"{f.relative_to(ROOT)}:{n.name}" for n in ast.parse(f.read_text()).body
                      if isinstance(n, ast.FunctionDef) and n.name == "power"]
    assert found == ["host/powerverb.py:power"], found
