"""No new import cycle among the repo's packages: a ratchet on the cycles that exist.

A cycle is a group of modules that reach each other through imports that run, function-level ones included (the cycles
hide there: at module level the graph is acyclic); an `if TYPE_CHECKING:` import is only read by the type checker and is no edge. import-linter (pyproject.toml [tool.importlinter]) checks the layers and the
forbidden pairs, and has no cycle contract, so this test is the one that stops a new loop from pushing. CYCLES lists the
strongly connected groups the repo has now (measured); the test demands exactly that set. A new group fails it and must be broken
or, if it is a deliberate lazy import (`# lazy: <reason>`, tests/test_lazy_imports.py), listed here with the reason. A cycle that is
broken fails it too until its group is removed from CYCLES, so the list only shrinks.
"""

import ast
import tomllib
from pathlib import Path
from typing import Any

from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "pyproject.toml")  # any Python change can add an import; the packages come from pyproject.toml
PACKAGES = tuple(tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["importlinter"]["root_packages"])
CYCLES: frozenset[tuple[str, ...]] = frozenset(
    {  # the strongly connected groups of modules (sorted names), measured at the audit-3 base
        ("control.cone", "control.envelope"),
        (
            "host.contract.calrows",
            "host.contract.routinerows",
            "host.contract.verbs",
            "host.contract.verbtable",
        ),  # verbs reads the table lazily; calrows and routinerows are the table's row modules
        ("host.link.linkio", "host.link.linklog"),
        ("host.rules.dynamics", "host.rules.plan"),
        ("host.served.realbuild", "host.served.reallive"),
        ("space.project", "space.space"),
        ("twin.fat", "twin.planes", "twin.proxies"),
        ("vision.camd", "vision.camd_http", "vision.camd_uds"),
    }
)


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _modules() -> dict[str, Path]:
    return {_module_name(p): p for pkg in PACKAGES for p in sorted((ROOT / pkg).rglob("*.py"))}


def _resolve(name: str, mods: dict[str, Path]) -> str | None:
    """The longest module (or package) named by a dotted name that exists in the repo, or None."""
    while name and name not in mods:
        name = name.rpartition(".")[0]
    return name or None


def _import_facts(rel: str, tree: ast.Module) -> dict[str, Any]:
    """One module's imports as dotted names (before they are resolved against the repo's modules) and its run-time import calls whose target
    is not a literal: a pure function of its text and path (tests/scanfacts.py caches it by content)."""
    parts = rel.removesuffix(".py").split("/")
    pkg = parts[
        :-1
    ]  # (the package a relative import resolves against: a module's own, a package's own for its __init__)
    targets: list[str] = []
    for node in _runtime_nodes(tree):
        if isinstance(node, ast.Import):
            targets += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative: from the module's package, up `level - 1` packages
                base = pkg[: len(pkg) - (node.level - 1)] if node.level > 1 else pkg
                full = ".".join(base + ([node.module] if node.module else []))
            else:
                full = node.module or ""
            targets += [full] + [f"{full}.{a.name}" for a in node.names]
        elif _is_import_call(node) and (name := _literal_name(node)):
            targets.append(name)
    dynamic = sum(1 for node in ast.walk(tree) if _is_import_call(node) and _literal_name(node) is None)
    return {"targets": targets, "dynamic": dynamic}


def _facts() -> dict[str, dict[str, Any]]:
    files = [p.relative_to(ROOT).as_posix() for p in _modules().values()]
    return scan(__file__, files, _import_facts, data=("CYCLES", "DYNAMIC_IMPORTS"))


def import_graph() -> dict[str, set[str]]:
    """module -> the first-party modules it imports anywhere in its source (function-level and relative imports included, and the
    module named by an importlib.import_module / __import__ call with a string literal). A dynamic target is not resolved here: those
    call sites are listed in DYNAMIC_IMPORTS, so a new one is a decision, not a silent hole in the graph."""
    mods = _modules()
    facts = _facts()
    graph: dict[str, set[str]] = {m: set() for m in mods}
    for m, path in mods.items():
        for t in facts[path.relative_to(ROOT).as_posix()]["targets"]:
            r = _resolve(t, mods)
            if r is not None and r.split(".")[0] in PACKAGES and r != m:
                graph[m].add(r)
    return graph


def _runtime_nodes(tree: ast.AST):
    """ast.walk without the bodies of `if TYPE_CHECKING:` (they are read by the type checker, never run: no import edge, so no cycle)."""
    todo = [tree]
    while todo:
        node = todo.pop()
        yield node
        if isinstance(node, ast.If) and (
            (isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING")
            or (isinstance(node.test, ast.Attribute) and node.test.attr == "TYPE_CHECKING")
        ):
            todo += [node.test, *node.orelse]
        else:
            todo += ast.iter_child_nodes(node)


def _is_import_call(node: ast.AST) -> bool:
    """importlib.import_module(...), import_module(...) or __import__(...)."""
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id in {"import_module", "__import__"}) or (
        isinstance(f, ast.Attribute)
        and f.attr == "import_module"
        and isinstance(f.value, ast.Name)
        and f.value.id == "importlib"
    )


def _literal_name(node: ast.AST) -> str | None:
    """The module an import-by-name call names with a string literal, or None when it is dynamic."""
    arg = node.args[0] if isinstance(node, ast.Call) and node.args else None
    return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None


def dynamic_imports() -> dict[str, int]:
    """first-party file -> how many import-by-name calls in it name their module at run time (no string literal)."""
    return {rel: n for rel, f in _facts().items() if (n := f["dynamic"])}


# file -> its run-time import calls (the module comes from data, so the graph cannot see the target). Each is a reviewed site: a
# new one fails the test until it is listed here with its reason, and a removed one fails until it is removed from the list.
DYNAMIC_IMPORTS: dict[str, int] = {
    "host/base/worker.py": 1,  # the worker's factory "module:name" (the worker process loads its own class)
    "host/contract/verbs.py": 1,  # a verb's choices source "module:name" (the verb table names it)
    "host/safety/planner.py": 1,  # the planner's state "module:name" (certjobs.Walks, served: above safety in the layers contract, so it is named as data, as the worker's factory is; loaded on the planner's thread)
    "ident/steps.py": 1,  # the identification step's module, by its step name (MODULE)
    "source/provenance.py": 1,  # the product's terms "module:fn" (TERMS)
    "vision/avsource.py": 1,  # PyObjC's frameworks (AVFoundation, CoreMedia, Quartz, dispatch, objc) by name: macOS only, loaded by the process that opens this source (#550)
}


def cycles(graph: dict[str, set[str]]) -> set[tuple[str, ...]]:
    """The non-trivial strongly connected groups of `graph` (Tarjan, iterative: the graph is deep)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    out: set[tuple[str, ...]] = set()
    for root in graph:
        if root in index:
            continue
        work = [(root, iter(sorted(graph[root])))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on_stack.add(root)
        while work:
            v, children = work[-1]
            for w in children:
                if w not in index:
                    index[w] = low[w] = len(index)
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(sorted(graph[w]))))
                    break
                if w in on_stack:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    group = []
                    while True:
                        w = stack.pop()
                        on_stack.discard(w)
                        group.append(w)
                        if w == v:
                            break
                    if len(group) > 1 or v in graph[v]:
                        out.add(tuple(sorted(group)))
    return out


def test_no_import_cycle_beyond_the_measured_ones():
    found = cycles(import_graph())
    new = sorted(found - CYCLES)
    gone = sorted(CYCLES - found)
    assert not new, (
        f"new import cycle(s) among first-party modules (function-level imports count): break them at their owner, or list each with its reason in tests/test_import_cycles.py CYCLES: {new}"
    )
    assert not gone, (
        f"a listed cycle is broken: remove it from CYCLES in tests/test_import_cycles.py (the list only shrinks): {gone}"
    )


def test_dynamic_imports_are_listed():
    """A call that imports by a name from data is a dependency the cycle graph cannot see: each such site is listed in
    DYNAMIC_IMPORTS with its reason, so a new one is reviewed (the import it names may close a cycle)."""
    found = dynamic_imports()
    new = {f: n for f, n in found.items() if DYNAMIC_IMPORTS.get(f) != n}
    gone = {f: n for f, n in DYNAMIC_IMPORTS.items() if found.get(f) != n}
    assert not new and not gone, (
        f"run-time import sites changed (list them in DYNAMIC_IMPORTS with the reason, or remove them): new {new}, gone {gone}"
    )
