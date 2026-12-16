"""The wall-clock guard: a test that compares a clock reading with a sub-second limit is a speed claim and carries the timing
marker, or derives its bound. The guard reads a clock through `time.X()` (monotonic, perf_counter, time and their `_ns` forms),
a name bound from them by import or assignment (`from time import monotonic as now`, `f = time.monotonic`), a module alias,
`loop.time()` on an asyncio loop, and a same-file helper whose return reads one. A reading held in a variable, or a clock
read inside a helper, is followed. The limit is a numeric literal or a name bound to one literal in the file, on either side
of the comparison, in an `assert` or in an `if` whose body raises AssertionError or calls pytest.fail. A nanosecond reading
(not divided back to seconds) takes its limit in nanoseconds (up to 1e9). The timing marker counts on the test, on its class,
or as a module-level `pytestmark`.

Not detected (the guard says nothing about them; a test using one must carry the timing marker by review): a clock read in
another module, a helper that returns a clock through an argument, `datetime.now()`, `getattr(time, 'x')`, a limit that is a
computed expression (`0.1 * k`), and a loop time read through a receiver not named like a loop. Its own cases are in the last test.
"""

from __future__ import annotations

import ast
from typing import NamedTuple

from tests.scanfacts import scan
from tests.test_repo_rules import tracked

SELECTED_BY = ("*.py",)  # any Python change can add or move a timing claim

_CLOCKS = frozenset({"monotonic", "time", "perf_counter", "monotonic_ns", "perf_counter_ns", "time_ns"})
_NS_CLOCKS = frozenset({"monotonic_ns", "perf_counter_ns", "time_ns"})
_LOOP_GETTERS = frozenset({"get_running_loop", "get_event_loop", "new_event_loop"})
NS_PER_S = 1_000_000_000


class Clocks(NamedTuple):
    fns: dict[str, bool]  # a bare name bound to a clock function -> it returns nanoseconds
    mods: frozenset[str]  # the names `time` is bound to (the module, an alias)
    helpers: dict[str, bool]  # same-file functions whose return reads a clock -> their return is nanoseconds


def _numeric(node: ast.AST) -> float | None:
    """The value of a numeric literal (a bool is not a number here), else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    return None


def _time_bindings(tree: ast.AST) -> tuple[dict[str, bool], frozenset[str]]:
    """The clock functions the file binds from `time` (by import or by `f = time.monotonic`), and the module's names."""
    fns: dict[str, bool] = {}
    mods = {"time"}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "time":
            fns |= {a.asname or a.name: a.name in _NS_CLOCKS for a in n.names if a.name in _CLOCKS}
        elif isinstance(n, ast.Import):
            mods |= {a.asname or a.name for a in n.names if a.name == "time"}
    for n in ast.walk(tree):  # an alias of a clock function, `now = time.monotonic`
        if (
            isinstance(n, ast.Assign)
            and isinstance(n.value, ast.Attribute)
            and n.value.attr in _CLOCKS
            and isinstance(n.value.value, ast.Name)
            and n.value.value.id in mods
        ):
            fns |= {t.id: n.value.attr in _NS_CLOCKS for t in n.targets if isinstance(t, ast.Name)}
    return fns, frozenset(mods)


def _is_loop(node: ast.AST) -> bool:
    """An asyncio loop by its name (`loop`, `self.loop`, `..._loop`) or by a getter call (`asyncio.get_running_loop()`)."""
    if isinstance(node, ast.Name):
        return node.id.endswith("loop")
    if isinstance(node, ast.Attribute):
        return node.attr.endswith("loop")
    if isinstance(node, ast.Call):
        f = node.func
        return (f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else "") in _LOOP_GETTERS
    return False


def _clock_call(c: ast.Call, k: Clocks) -> bool | None:
    """None when `c` is not a clock read; else whether the reading is in nanoseconds."""
    f = c.func
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in k.mods and f.attr in _CLOCKS:
        return f.attr in _NS_CLOCKS
    if isinstance(f, ast.Name) and f.id in k.fns:
        return k.fns[f.id]
    if isinstance(f, ast.Name) and f.id in k.helpers:
        return k.helpers[f.id]
    if isinstance(f, ast.Attribute) and f.attr in k.helpers:  # self.elapsed()
        return k.helpers[f.attr]
    if isinstance(f, ast.Attribute) and f.attr == "time" and not c.args and _is_loop(f.value):
        return False  # loop.time() is in seconds
    return None


def _reads(node: ast.AST, k: Clocks, tainted: dict[str, bool]) -> bool:
    """A clock read inside `node`, or a name held from one (`tainted`)."""
    return any(
        (isinstance(c, ast.Call) and _clock_call(c, k) is not None) or (isinstance(c, ast.Name) and c.id in tainted)
        for c in ast.walk(node)
    )


def _scaled(node: ast.AST) -> bool:
    """A power-of-ten factor that turns nanoseconds into seconds (or back): a literal of 1e6 or more, or 1e-6 or less."""
    v = _numeric(node)
    return v is not None and (abs(v) >= 1e6 or 0 < abs(v) <= 1e-6)


def _is_ns(node: ast.AST, k: Clocks, tainted: dict[str, bool]) -> bool:
    """A reading in nanoseconds: it holds a nanosecond clock or name, and no scaling in it brings it to seconds."""
    for b in ast.walk(node):
        if (
            isinstance(b, ast.BinOp)
            and isinstance(b.op, (ast.Div, ast.FloorDiv, ast.Mult))
            and (_scaled(b.left) or _scaled(b.right))
        ):
            return False
    return any(
        (isinstance(c, ast.Call) and _clock_call(c, k) is True) or (isinstance(c, ast.Name) and tainted.get(c.id))
        for c in ast.walk(node)
    )


def _tainted(fn: ast.AST, k: Clocks) -> dict[str, bool]:
    """Names assigned in `fn` from a clock reading, directly or through other such names, -> whether they hold nanoseconds."""
    assigns: list[tuple[ast.AST, list[ast.AST]]] = []
    for a in ast.walk(fn):
        if isinstance(a, ast.Assign):
            assigns.append((a.value, list(a.targets)))
        elif isinstance(a, (ast.AugAssign, ast.AnnAssign)) and a.value is not None:
            assigns.append((a.value, [a.target]))
    tainted: dict[str, bool] = {}
    grown = True
    while grown:
        grown = False
        for value, targets in assigns:
            if not _reads(value, k, tainted):
                continue
            ns = _is_ns(value, k, tainted)
            for x in (x for t in targets for x in ast.walk(t) if isinstance(x, ast.Name)):
                if x.id not in tainted:
                    tainted[x.id] = ns
                    grown = True
    return tainted


def _clocks(tree: ast.AST) -> Clocks:
    """The file's clock bindings, plus the same-file functions whose return reads a clock (a fixed point: helpers of helpers)."""
    fns, mods = _time_bindings(tree)
    k = Clocks(fns, mods, {})
    changed = True
    while changed:
        changed = False
        for f in ast.walk(tree):
            if not isinstance(f, ast.FunctionDef) or f.name in k.helpers:
                continue
            rets = [(r.value, _tainted(f, k)) for r in ast.walk(f) if isinstance(r, ast.Return) and r.value is not None]
            hit = [(v, t) for v, t in rets if _reads(v, k, t)]
            if hit:
                k.helpers[f.name] = any(_is_ns(v, k, t) for v, t in hit)
                changed = True
    return k


def _constants(tree: ast.AST) -> dict[str, float]:
    """Names bound in the file to one numeric literal only (`LIM = 0.2`): such a name is a literal limit."""
    seen: dict[str, list[float | None]] = {}
    for n in ast.walk(tree):
        targets, value = (
            ([*n.targets], n.value)
            if isinstance(n, ast.Assign)
            else ([n.target], n.value)
            if isinstance(n, ast.AnnAssign) and n.value is not None
            else ([], None)
        )
        for t in targets:
            for x in ast.walk(t):
                if isinstance(x, ast.Name):
                    seen.setdefault(x.id, []).append(_numeric(value) if t is x and value is not None else None)
    return {name: vals[0] for name, vals in seen.items() if len(vals) == 1 and vals[0] is not None}


def _limit(node: ast.AST, consts: dict[str, float]) -> float | None:
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    return _numeric(node)


def _sub_second(test: ast.AST, k: Clocks, tainted: dict[str, bool], consts: dict[str, float], failing: bool) -> bool:
    """An upper bound on a clock reading that is a literal under one second (a nanosecond reading: under 1e9), either way round.
    `failing` is an if whose body raises: there `reading > limit` is the bound, where an assert says `reading < limit`."""
    for c in ast.walk(test):
        if not isinstance(c, ast.Compare):
            continue
        operands = [c.left, *c.comparators]
        for op, lhs, rhs in zip(
            c.ops, operands, operands[1:], strict=False
        ):  # one pair per operator (operands has one more)
            if not isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                continue
            reading, limit = (lhs, rhs) if isinstance(op, (ast.Lt, ast.LtE)) != failing else (rhs, lhs)
            v = _limit(limit, consts)
            if v is not None and _reads(reading, k, tainted) and v <= (NS_PER_S if _is_ns(reading, k, tainted) else 1):
                return True
    return False


def _fails(node: ast.If) -> bool:
    """An `if` whose body raises AssertionError or calls pytest.fail: an assert written as a test."""
    for stmt in node.body:
        for s in ast.walk(stmt):
            if isinstance(s, ast.Raise) and s.exc is not None:
                e = s.exc.func if isinstance(s.exc, ast.Call) else s.exc
                if isinstance(e, ast.Name) and e.id == "AssertionError":
                    return True
            if isinstance(s, ast.Call) and (
                isinstance(s.func, ast.Attribute)
                and s.func.attr == "fail"
                or isinstance(s.func, ast.Name)
                and s.func.id == "fail"
            ):
                return True
    return False


def _checks(fn: ast.AST) -> list[tuple[int, ast.AST, bool]]:
    """(line, test, failing) of each assert in `fn` and each if that fails (see _fails)."""
    return [
        (n.lineno, n.test, isinstance(n, ast.If))
        for n in ast.walk(fn)
        if isinstance(n, ast.Assert) or (isinstance(n, ast.If) and _fails(n))
    ]


def _timing(node: ast.AST) -> bool:
    return "mark.timing" in ast.unparse(node)


def _module_timing(body: list[ast.stmt]) -> bool:
    """A `pytestmark = ...mark.timing...` statement in a module or class body."""
    return any(
        isinstance(s, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in s.targets)
        and _timing(s.value)
        for s in body
    )


def _exempt_functions(tree: ast.Module) -> set[int]:
    """ids of the functions a class-level timing mark covers (the class's decorator or its pytestmark)."""
    out: set[int] = set()
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef) and (any(_timing(d) for d in cls.decorator_list) or _module_timing(cls.body)):
            out |= {id(f) for f in ast.walk(cls) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return out


def _sub_second_wall_asserts(tree: ast.Module) -> list[int]:
    """Line numbers of the checks in unmarked functions (sync or async, in a file or class not marked timing) that compare a
    clock reading with a sub-second literal limit."""
    if _module_timing(tree.body):
        return []
    k = _clocks(tree)
    consts = _constants(tree)
    exempt = _exempt_functions(tree)
    lines: set[int] = set()
    for fn in ast.walk(tree):
        if (
            not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
            or id(fn) in exempt
            or any(_timing(d) for d in fn.decorator_list)
        ):
            continue
        tainted = _tainted(fn, k)
        lines |= {line for line, test, failing in _checks(fn) if _sub_second(test, k, tainted, consts, failing)}
    return sorted(lines)


def _wall_lines(rel: str, tree: ast.Module) -> list[int]:
    return _sub_second_wall_asserts(
        tree
    )  # (a pure function of the module's text: tests/scanfacts.py caches it by content)


def test_wall_clock_limits_under_a_second_are_timing_tests() -> None:
    """A check that compares a wall-clock reading with a literal limit under one second is a speed claim: it carries the
    timing marker (pyproject.toml; on the test, its class, or a module pytestmark), or its bound is derived (500 times a named
    structural quantity, a separation from a named constant). A literal sub-second wall limit fails on a loaded machine for no
    real reason (audit-3 tests:2). Async tests count."""
    files = [f for f in tracked(".py") if f.startswith("tests/test_")]
    found = scan(__file__, files, _wall_lines)
    bad = [f"{f}:{n}" for f in files for n in found[f]]
    assert not bad, f"sub-second wall limits (mark the test timing, or derive the bound): {bad}"


def test_the_sub_second_guard_sees_each_form_and_passes_the_derived_ones() -> None:
    """The guard's own cases, planted here (not in production files): every form it must catch, and the derived bounds and
    marked tests it must let through."""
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
        "ns clock": "import time\ndef test_x():\n    t = time.monotonic_ns()\n    assert time.monotonic_ns() - t < 2e8\n",
        "ns scaled to s": "import time\ndef test_x():\n    t = time.perf_counter_ns()\n    dt = (time.perf_counter_ns() - t) / 1e9\n    assert dt < 0.2\n",
        "loop.time": "import asyncio\nasync def test_x():\n    loop = asyncio.get_running_loop()\n    t = loop.time()\n    assert loop.time() - t < 0.2\n",
        "named limit": "import time\nLIM = 0.2\ndef test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < LIM\n",
        "if-raise": "import time\ndef test_x():\n    t = time.monotonic()\n    if time.monotonic() - t > 0.2:\n        raise AssertionError('slow')\n",
        "pytest.fail": "import time, pytest\ndef test_x():\n    t = time.monotonic()\n    if time.monotonic() - t > 0.2:\n        pytest.fail('slow')\n",
        "helper returns elapsed": "import time\nT0 = time.monotonic()\ndef _el():\n    return time.monotonic() - T0\ndef test_x():\n    assert _el() < 0.2\n",
        "helper of a helper": "import time\ndef _now():\n    return time.monotonic()\ndef _el():\n    return _now() - T0\ndef test_x():\n    assert _el() < 0.2\n",
        "clock alias": "import time\nnow = time.monotonic\ndef test_x():\n    t = now()\n    assert now() - t < 0.2\n",
    }
    for form, src in caught.items():
        assert _sub_second_wall_asserts(ast.parse(head + src)), form
    allowed = {
        "derived bound": "def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 500 * BOUND\n",
        "no clock": "def test_x():\n    assert len([1]) < 0.5\n",
        "timing marked": "@pytest.mark.timing\ndef test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 0.2\n",
        "timing marked class": "@pytest.mark.timing\nclass TestX:\n    def test_x(self):\n        t = time.monotonic()\n        assert time.monotonic() - t < 0.2\n",
        "timing marked module": "pytestmark = pytest.mark.timing\ndef test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 0.2\n",
        "a second or more": "def test_x():\n    t = time.monotonic()\n    assert time.monotonic() - t < 2.0\n",
        "ns under a second-scale limit": "import time\ndef test_x():\n    t = time.monotonic_ns()\n    assert time.monotonic_ns() - t < 2 * 10**9\n",
        "a sleep is not a reading": "import time\ndef test_x():\n    t = time.monotonic()\n    time.sleep(0.01)\n    assert time.monotonic() - t >= 0.01\n",
    }
    for form, src in allowed.items():
        assert not _sub_second_wall_asserts(ast.parse(head + src)), form
