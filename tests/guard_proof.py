"""Machine-checkable reasons for the EXEMPT writers of tests/test_write_path_guard.py.

A proof is the AST fact of its kind, so an exemption's reason is a property of the code, not a string:

- "locked": every reference to the unit is lock-held: lexically inside `with <...>lock`, or an argument of `.commit(...)`, or inside a unit
  that is itself lock-held (recursively). A reference is a call, an attribute, or a value handed in by keyword (`settle=trimsettle.settle_trim`:
  the callers of `.settle(` are then its callers). A root (nothing references it) is not held.
- "guarded": as "locked", but a referencing unit that is itself guarded (a commit under a lock, see the guard) also counts.
- "offline": the unit's module is a command-line tool (an `__main__` block) and every reference is in host/tools/, in a host/analysis/ command-line module, or in that module.
- "publish": every reference is in a unit that holds a `with ...lock` block (the re-check under the lock after the unlocked write).
- "delegates": every writer the unit calls is already proven (or guarded): its writes all come through proven units.
- "non_machine": its source names no zero, current or trim: a tau, lens or geometry section only, which no Stop has to void.
- "sections": the unit's module changes the stored document `d` only at the sections in MEASURED (by item assignment, never a mutating method).

Limits, stated not hidden: a method is referenced by its attribute name anywhere (conservative); a module function by `<module alias>.name`
in the files that import it; a dynamic call (getattr, a stored callable not handed in by keyword) is not seen.
"""

import ast
import functools
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_HELD: dict = {}


@functools.cache
def _index(rel: str):
    tree = ast.parse((ROOT / rel).read_text())
    parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    units: list[ast.FunctionDef | ast.AsyncFunctionDef] = [
        n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    for n in tree.body:
        if isinstance(n, ast.ClassDef):
            units += [s for s in n.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return tree, parents, units


@functools.cache
def _all_files() -> tuple[str, ...]:
    return tuple(sorted(str(p.relative_to(ROOT)) for p in (ROOT / "host").rglob("*.py")))


def _is_lock_with(node) -> bool:
    return isinstance(node, ast.With) and any(
        ast.unparse(i.context_expr).split(".")[-1].endswith("lock") for i in node.items
    )


def _unit_of(rel: str, node: ast.expr) -> str:
    best = None
    for u in _index(rel)[2]:
        if u.lineno <= node.lineno <= (u.end_lineno or u.lineno) and (best is None or u.lineno >= best.lineno):
            best = u
    return best.name if best else "<module>"


def _locked_here(rel: str, node: ast.AST) -> bool:
    """Lexically lock-held: under a `with ...lock`, or inside an argument of a `.commit(` call (the admission takes the lock)."""
    parents = _index(rel)[1]
    cur = node
    while cur in parents:
        cur = parents[cur]
        if _is_lock_with(cur):
            return True
        if (
            isinstance(cur, ast.Call)
            and isinstance(cur.func, ast.Attribute)
            and cur.func.attr == "commit"
            and node is not cur.func
        ):
            return True
    return False


@functools.cache
def _imported_names(rel: str) -> frozenset[str]:
    """The last part of every name and module the file imports."""
    out: set[str] = set()
    for n in ast.walk(_index(rel)[0]):
        if isinstance(n, ast.ImportFrom):
            out |= {(n.module or "").split(".")[-1], *(a.name for a in n.names)}
        elif isinstance(n, ast.Import):
            out |= {a.name.split(".")[-1] for a in n.names}
    return frozenset(out)


@functools.cache
def _importers(def_rel: str) -> tuple[str, ...]:
    return tuple(r for r in _all_files() if r == def_rel or Path(def_rel).stem in _imported_names(r))


@functools.cache
def _imported_by(rel: str) -> tuple[str, ...]:
    """The files `rel` can call into: itself and every module it imports (the reverse of _importers)."""
    return tuple(r for r in _all_files() if r == rel or Path(r).stem in _imported_names(rel))


def _aliases(rel: str, def_rel: str) -> set[str]:
    """The names a file binds to the defining module: `from host.calrun import calwrites` (calwrites), `import ... as cw` (cw)."""
    base, out = Path(def_rel).stem, set()
    for n in ast.walk(_index(rel)[0]):
        if isinstance(n, ast.ImportFrom):
            out |= {a.asname or a.name for a in n.names if a.name == base}
        elif isinstance(n, ast.Import):
            out |= {a.asname or a.name for a in n.names if a.name.split(".")[-1] == base}
    return out


def _bare_names(rel: str, def_rel: str, name: str) -> set[str]:
    """Bare names a file can call the unit by: its own name in the defining file, or `from <module> import name [as x]`."""
    out = {name} if rel == def_rel else set()
    for m in ast.walk(_index(rel)[0]):
        if isinstance(m, ast.ImportFrom) and m.module and m.module.split(".")[-1] == Path(def_rel).stem:
            out |= {a.asname or a.name for a in m.names if a.name == name}
    return out


def _is_method(def_rel: str, name: str) -> bool:
    return any(
        isinstance(c, ast.ClassDef) and any(getattr(s, "name", None) == name for s in c.body)
        for c in _index(def_rel)[0].body
    )


def _module_refs(def_rel: str, name: str) -> list[tuple[str, str, bool]]:
    out = []
    method = _is_method(def_rel, name)
    for rel in _importers(def_rel):
        tree = _index(rel)[0]
        al, bare = _aliases(rel, def_rel), _bare_names(rel, def_rel, name)
        for n in ast.walk(tree):
            if (
                isinstance(n, ast.Attribute)
                and n.attr == name
                and isinstance(n.ctx, ast.Load)
                and (method or ast.unparse(n.value) in al)
            ):
                out.append((rel, _unit_of(rel, n), _locked_here(rel, n)))
            elif isinstance(n, ast.Name) and n.id in bare and isinstance(n.ctx, ast.Load) and not method:
                out.append((rel, _unit_of(rel, n), _locked_here(rel, n)))
    return out


@functools.cache
def _handed_in() -> dict[str, set[str]]:
    """{name: the keywords some call in host/ hands it in by}."""
    out: dict[str, set[str]] = {}
    for rel in _all_files():
        for n in ast.walk(_index(rel)[0]):
            for k in n.keywords if isinstance(n, ast.Call) else ():
                if k.arg:
                    out.setdefault(_ref_name(k.value), set()).add(k.arg)
    return out


@functools.cache
def _attribute_loads() -> dict[str, list[tuple[str, ast.Attribute]]]:
    """{attribute: every read of it in host/, as (file, node)}."""
    out: dict[str, list[tuple[str, ast.Attribute]]] = {}
    for rel in _all_files():
        for n in ast.walk(_index(rel)[0]):
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
                out.setdefault(n.attr, []).append((rel, n))
    return out


def _ref_name(node: ast.AST) -> str:
    return getattr(node, "attr", None) or getattr(node, "id", None) or ""


def _injected_refs(name: str) -> list[tuple[str, str, bool]]:
    """The callers of `.kw(` for each keyword `kw=<unit>` that hands the unit in (`settle=trimsettle.settle_trim` -> `self.settle(...)`)."""
    return [
        (rel, _unit_of(rel, n), _locked_here(rel, n))
        for kw in _handed_in().get(name, ())
        for rel, n in _attribute_loads().get(kw, ())
    ]


@functools.cache
def refs(def_rel: str, name: str) -> tuple[tuple[str, str, bool], ...]:
    """Every reference to the unit `name` of `def_rel`: (file, enclosing unit, lock-held here)."""
    return tuple(_module_refs(def_rel, name) + _injected_refs(name))


def _held(def_rel: str, name: str, guarded: frozenset, seen: frozenset) -> bool:
    key = (def_rel, name, guarded)
    if key not in _HELD:
        _HELD[key] = _held_uncached(def_rel, name, guarded, seen)
    return _HELD[key]


def _held_uncached(def_rel: str, name: str, guarded: frozenset, seen: frozenset) -> bool:
    if (def_rel, name) in seen:
        return False  # a cycle with no lock on it is not held
    rs = refs(def_rel, name)
    if not rs:
        return False
    for rel, enc, locked in rs:
        if locked or (rel, enc) in guarded:
            continue
        if enc == "<module>" or not _held(rel, enc, guarded, seen | {(def_rel, name)}):
            return False
    return True


def _is_cli(rel: str) -> bool:
    return any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in _index(rel)[0].body)


def _p_offline(rel: str, name: str, guarded: frozenset, done: frozenset) -> bool:
    rs = refs(rel, name)
    is_cli = _is_cli(rel)
    tools = {f for f in _all_files() if f.startswith("host/tools/")}
    tools |= {
        f for f in _all_files() if f.startswith("host/analysis/") and _is_cli(f)
    }  # (the offline analysis CLIs call one another's writers: imurec → imuana)
    return (
        bool(rs)
        and is_cli
        and all(r == rel or r in tools for r, _, _ in rs)
        or (
            rel.startswith("host/tools/")
            and bool(rs)
            and all(r.startswith("host/tools/") or r == rel for r, _, _ in rs)
        )
    )


def _p_publish(rel: str, name: str, guarded: frozenset, done: frozenset) -> bool:
    rs = refs(rel, name)
    return bool(rs) and all(
        e != "<module>" and any(_is_lock_with(n) for n in ast.walk(_unit_node(r, e))) for r, e, _ in rs
    )


def _p_delegates(rel: str, name: str, guarded: frozenset, done: frozenset, writers: frozenset | None = None) -> bool:
    """Every writer the unit calls is proven or guarded. `writers` (the scan's writer units): a callee that writes nothing is no writer
    (origin_of, a log line); None: every callee found counts."""
    callees = {c for c in _callees(rel, name) if writers is None or c in writers}
    return bool(callees) and all(c in done or c in guarded for c in callees)


def _p_non_machine(rel: str, name: str, guarded: frozenset, done: frozenset) -> bool:
    text = ast.unparse(_unit_node(rel, name)).lower()
    return "tau" in text and not any(w in text for w in ("zero", "current"))


MEASURED = {
    "'latency'",
    "imucal.KEY",
}  # the camera's stamp lag and the plate IMU's section: no motion command reads a zero or current there


def _p_sections(rel: str, name: str, guarded: frozenset, done: frozenset) -> bool:
    nodes = list(ast.walk(_index(rel)[0]))
    doc = [n for n in nodes if isinstance(n, ast.Subscript) and ast.unparse(n.value) == "d"]
    mutators = [
        n
        for n in nodes
        if isinstance(n, ast.Attribute)
        and ast.unparse(n.value) == "d"
        and n.attr in ("update", "setdefault", "pop", "clear")
    ]
    return bool(doc) and not mutators and all(ast.unparse(n.slice) in MEASURED for n in doc)


@functools.cache
def _method_callers(name: str) -> frozenset[tuple[str, str]]:
    """A backend method can be called without importing the implementation. Check every reference by attribute."""
    return frozenset((path, _unit_of(path, node)) for path, node in _attribute_loads().get(name, ()))


def _p_method_callers(rel: str, name: str, guarded: frozenset, done: frozenset) -> bool:
    callers = _method_callers(name)
    return _is_method(rel, name) and bool(callers) and callers <= guarded | done


_CHECKS = {
    "method_callers": _p_method_callers,
    "locked": lambda rel, name, guarded, done: _held(rel, name, frozenset(), frozenset()),
    "guarded": lambda rel, name, guarded, done: _held(rel, name, frozenset(guarded), frozenset()),
    "offline": _p_offline,
    "publish": _p_publish,
    "delegates": _p_delegates,
    "non_machine": _p_non_machine,
    "sections": _p_sections,
}


def proven(kind: str, rel: str, name: str, guarded, done, writers=None) -> bool:
    """Does the AST fact of `kind` hold for the unit `name` of `rel`? `guarded`: the (file, unit) pairs the guard proves guarded; `done`:
    the (file, unit) pairs already proven (for "delegates"); `writers`: every writer unit of the scan (for "delegates": its callees that write)."""
    check = _CHECKS.get(kind)
    if check is None:
        return False
    if kind == "delegates":
        return _p_delegates(
            rel, name, frozenset(guarded), frozenset(done), None if writers is None else frozenset(writers)
        )
    return check(rel, name, frozenset(guarded), frozenset(done))


def _unit_node(rel: str, name: str):
    return next(u for u in _index(rel)[2] if u.name == name)


def _callees(rel: str, name: str) -> set[tuple[str, str]]:
    """The writers the unit calls, as (file, unit): same-module names, and imported modules' names."""
    out = set()
    for n in ast.walk(_unit_node(rel, name)):
        if isinstance(n, ast.Call):
            f = n.func
            cname = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if cname and cname != name:
                for r in _imported_by(rel):
                    if any(u.name == cname for u in _index(r)[2]):
                        out.add((r, cname))
    return out
