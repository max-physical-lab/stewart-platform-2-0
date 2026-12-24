"""A test's session fake is built by tests/livestub.py session_stub (the served Session's teardown surface)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tests/*.py",)


def _callee(f: ast.expr) -> str:
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _calls(tree: ast.AST) -> set[str]:
    return {_callee(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}


def _candidates(tree: ast.AST) -> list[tuple[int, str | None]]:
    """(line, callee) of each SimpleNamespace that has a `runner` (callee None: always hand-written) and of each call assigned to `.session`
    (hand-written unless its callee is one of `built`)."""
    out: list[tuple[int, str | None]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and _callee(node.func) == "SimpleNamespace"
            and any(k.arg == "runner" for k in node.keywords)
        ):
            out.append((node.lineno, None))
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Attribute) and t.attr == "session" for t in node.targets
        ):
            value = node.value
            if isinstance(value, ast.Call) and _callee(value.func) == "cast" and len(value.args) == 2:
                value = value.args[1]  # (cast(Any, X) is X)
            if isinstance(value, ast.Call):
                out.append((node.lineno, _callee(value.func)))
    return out


def _hand_written(tree: ast.AST, built: set[str]) -> list[int]:
    """The lines with a SimpleNamespace that has a `runner`, or a call assigned to `.session` that is not one of `built`."""
    return sorted({line for line, callee in _candidates(tree) if callee is None or callee not in built})


def _stub_facts(rel: str, tree: ast.Module) -> dict[str, Any]:
    """One test module's side of the rule (a pure function of its text, cached by content: tests/scanfacts.py): the functions and classes
    that build on session_stub, and the candidates, judged once `built` is known across the modules."""
    stubbers = {
        n.name
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.ClassDef))
        and not n.name.startswith("test_")
        and "session_stub" in _calls(n)
    }
    return {"stubbers": sorted(stubbers), "candidates": _candidates(tree)}


def test_no_hand_written_session_stubs() -> None:
    """A test's session fake is session_stub, or a function or class of the tests that builds on it. One written by hand drifts from the
    served Session (#171, #172: a missing `runner` failed three tests and hid a real demote check)."""
    facts = scan(__file__, [f"tests/{p.name}" for p in sorted((ROOT / "tests").glob("*.py"))], _stub_facts)
    built = {"session_stub"} | {name for v in facts.values() for name in v["stubbers"]}
    bad = {
        f.removeprefix("tests/"): lines
        for f, v in facts.items()
        if (lines := sorted({n for n, callee in v["candidates"] if callee is None or callee not in built}))
    }
    assert not bad, (
        f"hand-written session stubs (use tests/livestub.py session_stub and runner_stub), file: lines: {bad}"
    )


def test_a_hand_written_stub_is_seen() -> None:
    src = "live.session = SimpleNamespace(host=None)\ns = SimpleNamespace(runner=None)\nlive.session = cast(Any, Fake(1))\nlive.session = session_stub()\n"
    assert _hand_written(ast.parse(src), {"session_stub"}) == [1, 2, 3]


def test_session_stub_has_the_teardown_surface_the_served_session_reads() -> None:
    """session_stub carries what the teardown reads of a Session: the runner (its lock, failed, mark, since), the log, the machine and the host."""
    from tests.livestub import session_stub

    s = session_stub()
    assert (
        s.runner.failed is None
        and hasattr(s.runner.lock, "__enter__")
        and callable(s.runner.since)
        and callable(s.runner.mark)
    )
    assert callable(s.log.add) and hasattr(s, "machine") and s.host is None
