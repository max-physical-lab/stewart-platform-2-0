"""The wall-clock guard: a test that compares a clock reading with a sub-second literal is a speed claim and carries the timing
marker, or derives its bound. The guard finds the readings through `time.X()` calls, the names a from-import binds, a module alias,
and the variables they are assigned to; the limit may be on either side of the comparison. Its own cases are in the last test."""

from __future__ import annotations

import ast

from tests.test_repo_rules import ROOT, tracked

SELECTED_BY = ("*.py",)  # any Python change can add or move a timing claim


_CLOCKS = frozenset({"monotonic", "time", "perf_counter"})


def _time_names(tree: ast.AST) -> tuple[frozenset[str], frozenset[str]]:
    """(the clock functions, the module aliases) the file binds from `time`: `from time import monotonic as now`, `import time as t`."""
    fns: set[str] = set()
    mods: set[str] = {"time"}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "time":
            fns |= {a.asname or a.name for a in n.names if a.name in _CLOCKS}
        elif isinstance(n, ast.Import):
            mods |= {a.asname or a.name for a in n.names if a.name == "time"}
    return frozenset(fns), frozenset(mods)


def _reads_clock(node: ast.AST, names: tuple[frozenset[str], frozenset[str]], tainted: frozenset[str] = frozenset()) -> bool:
    """A wall-clock call in `node` (time.X(), or a bound name of it), or a name `tainted` with one (a reading kept in a variable)."""
    fns, mods = names
    for c in ast.walk(node):
        if isinstance(c, ast.Call) and ((isinstance(c.func, ast.Attribute) and c.func.attr in _CLOCKS and isinstance(c.func.value, ast.Name)
                                         and c.func.value.id in mods) or (isinstance(c.func, ast.Name) and c.func.id in fns)):
            return True
        if isinstance(c, ast.Name) and c.id in tainted:
            return True
    return False


def _clock_tainted(fn: ast.AST, names: tuple[frozenset[str], frozenset[str]]) -> frozenset[str]:
    """Names assigned in `fn` from a wall-clock reading, directly or through other such names (a fixed point over the assignments)."""
    assigns: list[tuple[ast.AST, list[ast.AST]]] = []
    for a in ast.walk(fn):
        if isinstance(a, ast.Assign):
            assigns.append((a.value, list(a.targets)))
        elif isinstance(a, (ast.AugAssign, ast.AnnAssign)) and a.value is not None:
            assigns.append((a.value, [a.target]))
    tainted: set[str] = set()
    grown = True
    while grown:
        grown = False
        for value, targets in assigns:
            if not _reads_clock(value, names, frozenset(tainted)):
                continue
            for x in (x for t in targets for x in ast.walk(t) if isinstance(x, ast.Name)):
                if x.id not in tainted:
                    tainted.add(x.id)
                    grown = True
    return frozenset(tainted)


def _is_sub_second_literal(node: ast.AST) -> bool:
    """A numeric literal up to one second (`0.2`, `1`, `1.0`); a bool is not a limit."""
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool) and node.value <= 1


def _sub_second_limit(test: ast.AST, names: tuple[frozenset[str], frozenset[str]], tainted: frozenset[str]) -> bool:
    """A comparison of a wall-clock reading with a literal limit under one second, either way round: `reading < 0.x`,
    `0.x > reading` (and the <=, >= forms). The literal is the limit itself, not a term of a derived bound."""
    for c in ast.walk(test):
        if isinstance(c, ast.Compare):
            operands = [c.left, *c.comparators]
            for op, lhs, rhs in zip(c.ops, operands, operands[1:], strict=False):  # one pair per operator (operands has one more)
                if isinstance(op, (ast.Lt, ast.LtE)) and _reads_clock(lhs, names, tainted) and _is_sub_second_literal(rhs):
                    return True
                if isinstance(op, (ast.Gt, ast.GtE)) and _reads_clock(rhs, names, tainted) and _is_sub_second_literal(lhs):
                    return True
    return False


def _sub_second_wall_asserts(tree: ast.AST) -> list[int]:
    """Line numbers of the asserts in unmarked test functions (sync or async) that compare a clock reading with a sub-second literal."""
    names = _time_names(tree)
    lines: set[int] = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or any("mark.timing" in ast.unparse(d) for d in fn.decorator_list):
            continue
        tainted = _clock_tainted(fn, names)
        lines |= {a.lineno for a in ast.walk(fn) if isinstance(a, ast.Assert) and _sub_second_limit(a.test, names, tainted)}
    return sorted(lines)


def test_wall_clock_limits_under_a_second_are_timing_tests() -> None:
    """An assert that compares a wall-clock reading with a literal limit under one second is a speed claim: it carries the
    timing marker (pyproject.toml), or its bound is derived (500 times a named structural quantity, a separation from a
    named constant). A literal sub-second wall limit fails on a loaded machine for no real reason (audit-3 tests:2). The reading may
    be direct, held in a variable, or bound by a from-import; the limit may be on either side; async tests count."""
    bad = []
    for f in tracked(".py"):
        if not f.startswith("tests/test_"):
            continue
        bad += [f"{f}:{n}" for n in _sub_second_wall_asserts(ast.parse((ROOT / f).read_text()))]
    assert not bad, f"sub-second wall limits (mark the test timing, or derive the bound): {bad}"


def test_the_sub_second_guard_sees_each_form_and_passes_the_derived_ones() -> None:
    """The guard's own cases: every form it must catch, and the derived bounds and marked tests it must let through."""
    head = "import time\nfrom time import monotonic\n"
    caught = {
        "direct": "def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 0.2\n",
        "reversed": "def test_x():\n    t = time.monotonic()\n    assert 0.2 > time.monotonic() - t\n",
        "via a variable": "def test_x():\n    t = time.monotonic()\n    dt = time.monotonic() - t\n    assert dt < 0.2\n",
        "from-import": "def test_x():\n    t = monotonic()\n    assert monotonic() - t < 0.2\n",
        "integer one": "def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 1\n",
        "float one": "def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 1.0\n",
        "async def": "async def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 0.2\n",
        "module alias": "import time as tm\ndef test_x():\n    t = tm.monotonic()\n    assert tm.monotonic() - t <= 0.5\n",
    }
    for form, src in caught.items():
        assert _sub_second_wall_asserts(ast.parse(head + src)), form
    allowed = {
        "derived bound": "def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 500 * BOUND\n",
        "no clock": "def test_x():\n    assert len([1]) < 0.5\n",
        "timing marked": "@pytest.mark.timing\ndef test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 0.2\n",
        "a second or more": "def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 2.0\n",
    }
    for form, src in allowed.items():
        assert not _sub_second_wall_asserts(ast.parse(head + src)), form
