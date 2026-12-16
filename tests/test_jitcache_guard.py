"""The kernel modules' guards over the whole repo (AST only): every module with
cached kernels keys them to its import closure (fresh(__file__) before its
first kernel, source/jitcache.py), and no kernel closure reads a file or the
environment at import (numba would freeze it into kernels the shared cache
hands to every checkout). Moved from tests/test_jitcache.py so that any Python
change selects only these (source/affected.py), not its compiling subprocesses."""

import ast
import subprocess

from source import closure
from tests.scanfacts import scan

ROOT = closure.ROOT
SELECTED_BY = ("*.py",)  # every kernel module and its closure: any Python change (source/affected.py)


def test_trees_closure_reaches_what_they_inline():
    got = closure.imports(["space/nbtree.py"])
    assert {"space/nbgeom.py", "space/nbfall.py", "space/nbtri.py", "space/ik.py"} <= got
    assert {"space/nbtree.py", "space/nbgeom.py"} <= closure.imports(["space/nbprobe.py"])


def _cached_module(tree) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "cache" and getattr(node.value, "value", None) is True:
            return True
    return any(
        isinstance(n, ast.ImportFrom)
        and n.module in ("ik", "space.ik", "nbjit", "space.nbjit")
        and any(a.name == "njit" for a in n.names)
        for n in tree.body
    )  # space/'s njit: cache=True (space/nbjit.py, re-exported by space/ik.py)


def _fresh_verdict(rel: str, tree: ast.Module) -> str | None:
    """None: no cached kernel in this module. "": its fresh(__file__) comes before its first kernel. Else what is wrong (a pure function of the
    module's text: tests/scanfacts.py caches it by content)."""
    if not _cached_module(tree):
        return None
    defs = [i for i, n in enumerate(tree.body) if isinstance(n, ast.FunctionDef) and n.decorator_list]
    if not defs:  # no kernel of its own (space/nbjit.py: the decorator)
        return None
    calls = [
        i
        for i, n in enumerate(tree.body)
        if isinstance(n, ast.Expr)
        and isinstance(n.value, ast.Call)
        and getattr(n.value.func, "id", None) == "fresh"
        and [getattr(a, "id", None) for a in n.value.args] == ["__file__"]
    ]
    if not calls:
        return f"{rel}: cached kernels without a module-level fresh(__file__)"
    return "" if calls[0] < defs[0] else f"{rel}: fresh(__file__) after its first decorated def"


def test_every_cached_kernel_module_calls_fresh_before_its_first_kernel():
    files = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    verdicts = scan(__file__, [f for f in files if not f.startswith(("tests/", "source/"))], _fresh_verdict)
    wrong = [v for v in verdicts.values() if v]
    assert not wrong, wrong[0]
    assert sum(v == "" for v in verdicts.values()) >= 18


READS = {"open", "read_text", "read_bytes", "load", "loads", "getenv", "fromfile", "loadtxt", "genfromtxt"}


def _import_time_reads(tree: ast.Module) -> list[str]:
    """Calls and environment reads that run when the module is imported (function bodies do not)."""
    out: list[str] = []
    todo: list[ast.AST] = list(tree.body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name in READS:
                out.append(f"{name}() line {node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr == "environ":
            out.append(f"environ line {node.lineno}")
        todo.extend(ast.iter_child_nodes(node))
    return out


def test_no_kernel_closure_reads_files_or_the_environment_at_import():
    """numba freezes module globals into a kernel, and the shared cache keys only sources: an asset or a
    setting read at import would be baked in, then loaded by checkouts with other assets."""
    files = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    owners = [
        f for f in files if not f.startswith(("tests/", "source/")) and "fresh(__file__)" in (ROOT / f).read_text()
    ]
    assert len(owners) >= 18
    bad = {
        f: r
        for f in sorted(closure.imports(owners))
        if not f.startswith("source/") and (r := _import_time_reads(ast.parse((ROOT / f).read_text())))
    }
    assert not bad, f"import-time reads in kernel closures: {bad}"
