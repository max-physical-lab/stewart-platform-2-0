"""A test never skips silently (docs/pitfalls.md): each skip or xfail a test takes is declared with the `allowed` mark, and tests/allowance.py
judges every run against that mark.

The AST guard finds each test that can skip or xfail (a pytest.skip, xfail or importorskip call in its body; a skip, skipif, xfail or
needs_host mark on it, on its class, or on the module; a module-level alias of such a mark that it names) and each test declared with
`allowed`. The two sets must be equal: an undeclared site fails, and a declared test that no longer skips is stale and fails too. A mark a
helper builds (test_one_implementation's xfail registries, both empty) is judged at run time only. The gate tests run a pytester session with
the plugin: an undeclared skip, xfail or module skip fails; a declared premise or gap passes and is listed."""

from __future__ import annotations

import ast
from typing import Any

import pytest

from tests import allowance
from tests.scanfacts import scan
from tests.test_repo_rules import tracked

pytest_plugins = ["pytester"]

SKIP_MARKS = {
    "skip",
    "skipif",
    "xfail",
    "needs_host",
}  # the marks that take a test off the run (needs_host: tests/conftest.py)
SKIP_CALLS = {"skip", "xfail", "importorskip"}  # the pytest calls that take a test off the run from its body
_Fn = ast.FunctionDef | ast.AsyncFunctionDef


def _pytest_call(node: ast.AST, names: set[str]) -> bool:
    """A call of pytest.<name> for a name in `names`."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in names
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "pytest"
    )


def _mark_call(node: ast.AST) -> bool:
    """A call on pytest.mark of skip, skipif, xfail or needs_host: it can take a test off the run."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SKIP_MARKS):
        return False
    mark = node.func.value
    return (
        isinstance(mark, ast.Attribute)
        and mark.attr == "mark"
        and isinstance(mark.value, ast.Name)
        and mark.value.id == "pytest"
    )


def _allowed_call(node: ast.AST) -> bool:
    """A call of the declaration, `allowed(...)` or `allowance.allowed(...)`."""
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id == "allowed") or (isinstance(f, ast.Attribute) and f.attr == "allowed")


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _module_marks(tree: ast.Module) -> tuple[set[str], bool, bool]:
    """The module-level names bound to a skip mark (or to a value holding one), and whether the module's pytestmark holds a skip mark and
    whether it holds a declaration: a pytestmark reaches every test in the module."""
    aliases: set[str] = set()
    skip = declared = False
    for stmt in tree.body:
        if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)):
            continue
        holds = any(_mark_call(n) for n in ast.walk(stmt.value)) or bool(_names(stmt.value) & aliases)
        if stmt.targets[0].id == "pytestmark":
            skip = skip or holds
            declared = declared or any(_allowed_call(n) for n in ast.walk(stmt.value))
        elif holds:
            aliases.add(stmt.targets[0].id)
    return aliases, skip, declared


def _above(fn: _Fn, cls: ast.ClassDef | None) -> list[ast.expr]:
    """The decorators that reach a test: its own and its class's."""
    return fn.decorator_list + (cls.decorator_list if cls is not None else [])


def _is_site(fn: _Fn, cls: ast.ClassDef | None, aliases: set[str], module_skip: bool) -> bool:
    """A test that can skip or xfail: a skip mark above it (or on the module), or a skip call in its body."""
    marked = any(_mark_call(d) or bool(_names(d) & aliases) for d in _above(fn, cls))
    return module_skip or marked or any(_pytest_call(n, SKIP_CALLS) for n in ast.walk(fn))


def _facts(rel: str, tree: ast.Module) -> dict[str, list[str]]:
    """One module's test functions that can skip or xfail (`sites`) and those declared with `allowed` (`declared`). A test's marks are its
    own decorators, its class's decorators and the module's pytestmark. A pure function of the module's text (tests/scanfacts.py caches it)."""
    aliases, module_skip, module_declared = _module_marks(tree)
    in_class = {id(f): cls for cls in ast.walk(tree) if isinstance(cls, ast.ClassDef) for f in cls.body}
    tests = [
        (fn, in_class.get(id(fn)))
        for fn in ast.walk(tree)
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith("test")
    ]
    sites = sorted({fn.name for fn, cls in tests if _is_site(fn, cls, aliases, module_skip)})
    declared = sorted(
        {fn.name for fn, cls in tests if module_declared or any(_allowed_call(d) for d in _above(fn, cls))}
    )
    return {"sites": sites, "declared": declared}


def test_no_test_skips_on_a_missing_tool() -> None:
    """pytest.skip hides a missing tool exactly as importorskip hides a package: the test passes with nothing checked. Every test that can skip
    or xfail carries the allowed mark (a premise or a gap), and a mark on a test that no longer skips is stale. The two sets are equal."""
    files = [f for f in tracked(".py") if f.startswith("tests/")]
    facts = scan(__file__, files, _facts)
    sites = {(f, n) for f, fact in facts.items() for n in fact["sites"]}
    declared = {(f, n) for f, fact in facts.items() for n in fact["declared"]}
    assert sites == declared, (
        f"skips or xfails without allowed(premise=…) or allowed(gap=…, why=…): {sorted(sites - declared)}; "
        f"allowed marks on tests that do not skip (stale): {sorted(declared - sites)}"
    )


# The gate's own tests: a pytester session loads the plugin (-p) and runs a file written here as text, so no skip appears in this file's AST.
GATE = ["-p", "tests.allowance", "-W", "ignore::pytest.PytestAssertRewriteWarning"]
SKIPS = 'import pytest\n\ndef test_a():\n    pytest.importorskip("no_such_package_for_the_gate")\n'
XFAILS = 'import pytest\n\ndef test_a():\n    pytest.xfail("no premise")\n'
MODULE_SKIP = 'import pytest\n\npytest.importorskip("no_such_package_for_the_gate")\n\ndef test_a():\n    pass\n'
PREMISE = (
    'from tests.allowance import allowed\nimport pytest\n\n@allowed(premise="gate premise")\n'
    'def test_a():\n    pytest.importorskip("no_such_package_for_the_gate")\n'
)
GAP = (
    'from tests.allowance import allowed\nimport pytest\n\n@allowed(gap=1, why="gate gap")\n'
    'def test_a():\n    pytest.importorskip("no_such_package_for_the_gate")\n'
)


def test_an_undeclared_skip_fails(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_skip_sample=SKIPS)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*undeclared skip (*): declare it*"])


def test_an_undeclared_xfail_fails(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_skip_sample=XFAILS)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*undeclared xfail (*): declare it*"])


def test_an_undeclared_module_skip_fails(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_skip_sample=MODULE_SKIP)
    result = pytester.runpytest(*GATE)
    assert result.ret != 0
    result.stdout.fnmatch_lines(["*undeclared module skip (*"])


def test_a_declared_premise_passes_and_is_listed(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allowance, "DECLARED", [])  # this run's list only: the outer run's summary must not carry it
    pytester.makepyfile(test_skip_sample=PREMISE)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        [
            "*declared skips and xfails: 1 premises (no issue), 0 gaps*",
            "*premise [[]skip] test_skip_sample.py::test_a: gate premise*",
        ]
    )


def test_a_declared_gap_passes_and_names_its_issue(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allowance, "DECLARED", [])
    pytester.makepyfile(test_skip_sample=GAP)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        [
            "*declared skips and xfails: 0 premises (no issue), 1 gaps*",
            "*gap #1 [[]skip] test_skip_sample.py::test_a: gate gap*",
        ]
    )


def test_allowed_refuses_a_declaration_without_its_reason() -> None:
    bad: dict[str, Any]
    for bad in (
        {},  # neither a premise nor a gap
        {"premise": "x", "gap": 1, "why": "y"},  # both
        {"premise": "x", "why": "y"},  # a premise takes no why
        {"premise": "   "},  # a premise says why
        {"gap": 0, "why": "y"},  # an issue number is positive
        {"gap": 1},  # a gap says why
    ):
        with pytest.raises(ValueError):
            allowance.allowed(**bad)
