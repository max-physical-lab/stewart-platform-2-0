"""numba's cache keyed to a module's whole import closure (source/jitcache.py):
an edit to a module a kernel inlines is compiled anew, even with the owner
file unchanged (11e5002 changed only nbfall and nbgeom, and the trees kept
the old code), and an unchanged tree still loads from the cache; another
checkout with the same sources loads it too (source/jitdir.py)."""

import ast
import os
import subprocess
import sys
import textwrap

from source import closure

ROOT = closure.ROOT


def test_trees_closure_reaches_what_they_inline():
    got = closure.imports(["space/nbtree.py"])
    assert {"space/nbgeom.py", "space/nbfall.py", "space/nbtri.py", "space/ik.py"} <= got
    assert {"space/nbtree.py", "space/nbgeom.py"} <= closure.imports(["space/nbprobe.py"])


def _cached_module(tree) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "cache" and getattr(node.value, "value", None) is True:
            return True
    return any(isinstance(n, ast.ImportFrom) and n.module in ("ik", "space.ik", "nbjit", "space.nbjit") and any(a.name == "njit" for a in n.names)
               for n in tree.body)  # space/'s njit: cache=True (space/nbjit.py, re-exported by space/ik.py)


def test_every_cached_kernel_module_calls_fresh_before_its_first_kernel():
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    checked = 0
    for f in files:
        if f.startswith(("tests/", "source/")):
            continue
        tree = ast.parse((ROOT / f).read_text())
        if not _cached_module(tree):
            continue
        defs = [i for i, n in enumerate(tree.body) if isinstance(n, ast.FunctionDef) and n.decorator_list]
        if not defs:  # no kernel of its own (space/nbjit.py: the decorator)
            continue
        calls = [i for i, n in enumerate(tree.body) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                 and getattr(n.value.func, "id", None) == "fresh"
                 and [getattr(a, "id", None) for a in n.value.args] == ["__file__"]]
        assert calls, f"{f}: cached kernels without a module-level fresh(__file__)"
        assert calls[0] < defs[0], f"{f}: fresh(__file__) after its first decorated def"
        checked += 1
    assert checked >= 18


RUN = textwrap.dedent("""
    import sys
    from pathlib import Path
    from source import closure
    closure.ROOT = Path(sys.argv[1])  # the scratch tree is the repo here
    from source import jitcache
    jitcache.ROOT = closure.ROOT
    sys.path.insert(0, sys.argv[1])
    from pkg import own
    print(own.f(), own.f.stats.cache_hits.get(own.f.signatures[0], 0) if own.f.signatures else 0)
""")


def _run(tree, cache=None):
    """own.f() in a process whose repo is `tree`, its kernels cached in `cache` (default: the tree's own)."""
    env = {**os.environ, "SP2_NUMBA_CACHE": str(cache or tree / "numba")}  # never the machine's shared cache
    out = subprocess.run([sys.executable, "-c", RUN, str(tree)], cwd=ROOT, capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    value, hits = out.stdout.split()
    return int(value), int(hits)


def _tree(root, k: int) -> None:
    """pkg/own.py's kernel returns J = 10·K, K two imports deep (pkg/deep.py)."""
    pkg = root / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "deep.py").write_text(f"K = {k}\n")
    (pkg / "dep.py").write_text("from .deep import K\nJ = K * 10\n")
    (pkg / "own.py").write_text(textwrap.dedent("""
        from numba import njit
        from source.jitcache import fresh
        from .dep import J
        fresh(__file__)

        @njit(cache=True)
        def f():
            return J
    """))


def test_an_inlined_dependency_two_deep_is_compiled_anew(tmp_path):
    _tree(tmp_path, 1)
    assert _run(tmp_path) == (10, 0)  # compiled, stored
    assert _run(tmp_path) == (10, 1)  # unchanged tree: from the cache
    (tmp_path / "pkg" / "deep.py").write_text("K = 2\n")  # the owner and its direct import untouched
    assert _run(tmp_path) == (20, 0)  # compiled anew: the old kernel's stamp is not this tree's
    assert _run(tmp_path) == (20, 1)


def test_checkouts_with_the_same_sources_share_kernels(tmp_path):
    """One directory per (module, closure key), every checkout's (source/jitdir.py)."""
    a, b, cache = tmp_path / "a", tmp_path / "b", tmp_path / "numba"
    _tree(a, 1)
    _tree(b, 1)
    assert _run(a, cache) == (10, 0)
    assert _run(b, cache) == (10, 1)  # another checkout, the same sources: a's kernel
    (b / "pkg" / "deep.py").write_text("K = 2\n")
    assert _run(b, cache) == (20, 0)
    assert _run(a, cache) == (10, 1)  # a's entry stays: b had no shared index to overwrite
    assert len(list(cache.glob("*/pkg/own.py/*"))) == 2


def test_a_shared_index_is_saved_under_its_lock():
    """numba saves the index, then the data: two processes adding signatures to one shared
    index at once could leave it naming the other's data. The locator and the lock are in place."""
    from numba.core import caching  # noqa: PLC0415

    from source import jitcache  # noqa: PLC0415
    assert caching.CacheImpl._locator_classes[0] is jitcache.ClosureLocator
    assert caching.IndexDataCacheFile.save is jitcache._locked_save
