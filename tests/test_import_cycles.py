"""No new import cycle among the repo's packages: a ratchet on the cycles that exist.

A cycle is a group of modules that reach each other through imports of any kind, function-level ones included (the cycles
hide there: at module level the graph is acyclic). import-linter (pyproject.toml [tool.importlinter]) checks the layers and the
forbidden pairs, and has no cycle contract, so this test is the one that stops a new loop from pushing. CYCLES lists the
strongly connected groups the repo has now (measured); the test demands exactly that set. A new group fails it and must be broken
or, if it is a deliberate lazy import (`# lazy: <reason>`, tests/test_lazy_imports.py), listed here with the reason. A cycle that is
broken fails it too until its group is removed from CYCLES, so the list only shrinks.
"""

import ast
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "pyproject.toml")  # any Python change can add an import; the packages come from pyproject.toml
PACKAGES = tuple(tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["importlinter"]["root_packages"])
CYCLES: frozenset[tuple[str, ...]] = frozenset({  # the strongly connected groups of modules (sorted names), measured at the audit-3 base
    ("control.cone", "control.envelope"),
    ("host.contract.verbs", "host.contract.verbtable"),
    ("host.cranklevel.rigengine", "host.cranklevel.rigfold"),
    ("host.link.linkio", "host.link.linklog"),
    ("host.rules.dynamics", "host.rules.plan"),
    ("host.served.realbuild", "host.served.reallive"),
    ("host.session.modectx", "host.session.modes", "host.session.simtrial"),
    ("plant.bank", "plant.bankview"),
    ("space.project", "space.space"),
    ("twin.fat", "twin.planes", "twin.proxies"),
    ("vision.camd", "vision.camd_http", "vision.camd_uds"),
})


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


def import_graph() -> dict[str, set[str]]:
    """module -> the first-party modules it imports anywhere in its source (function-level and relative imports included)."""
    mods = _modules()
    graph: dict[str, set[str]] = {m: set() for m in mods}
    for m, path in mods.items():
        pkg = m.split(".") if path.name == "__init__.py" else m.split(".")[:-1]
        targets: list[str] = []
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                targets += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:  # relative: from the module's package, up `level - 1` packages
                    base = pkg[: len(pkg) - (node.level - 1)] if node.level > 1 else pkg
                    full = ".".join(base + ([node.module] if node.module else []))
                else:
                    full = node.module or ""
                targets += [full] + [f"{full}.{a.name}" for a in node.names]
        for t in targets:
            r = _resolve(t, mods)
            if r is not None and r.split(".")[0] in PACKAGES and r != m:
                graph[m].add(r)
    return graph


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
    assert not new, ("new import cycle(s) among first-party modules (function-level imports count): break them at their owner, "
                     f"or list each with its reason in tests/test_import_cycles.py CYCLES: {new}")
    assert not gone, f"a listed cycle is broken: remove it from CYCLES in tests/test_import_cycles.py (the list only shrinks): {gone}"
