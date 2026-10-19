"""numba's cache keyed to a module's whole import closure (source/jitcache.py):
an edit to a module a kernel inlines is compiled anew, even with the owner
file unchanged (11e5002 changed only nbfall and nbgeom, and the trees kept
the old code), and an unchanged tree still loads from the cache; another
checkout with the same sources loads it too (source/jitdir.py)."""

import os
import subprocess
import sys
import textwrap
import time

import pytest

from source import closure

ROOT = closure.ROOT


RUN = textwrap.dedent("""
    import os, sys, time
    from pathlib import Path
    from source import closure, imported
    closure.ROOT = Path(sys.argv[1])  # the scratch tree is the repo here
    if sys.argv[2] != "unrecorded":
        imported._ROOT = sys.argv[1] + os.sep  # recorded as the repo's modules are
    from source import jitcache
    jitcache.ROOT = closure.ROOT
    sys.path.insert(0, sys.argv[1])
    if sys.argv[2] != "plain":  # a merge lands mid-process: pkg.deep v1 runs, the disk says v2
        from pkg import dep
        (Path(sys.argv[1]) / "pkg" / "deep.py").write_text("K = 2\\n")
    from pkg import own
    print(own.f(), own.f.stats.cache_hits.get(own.f.signatures[0], 0) if own.f.signatures else 0)
""")


def _run(tree, cache=None, mode="plain"):
    """own.f() in a process whose repo is `tree`, its kernels cached in `cache` (default: the tree's own)."""
    # never the machine's shared cache; no .pyc: pkg/deep.py is rewritten with a same-size body within the same
    # second, and a .pyc is validated by whole-second mtime and size, so a fast box loaded the stale v1 bytecode
    env = {**os.environ, "SP2_NUMBA_CACHE": str(cache or tree / "numba"), "PYTHONDONTWRITEBYTECODE": "1"}
    out = subprocess.run([sys.executable, "-c", RUN, str(tree), mode], cwd=ROOT, capture_output=True, text=True,
                         env=env)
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
    assert caching.IndexDataCacheFile._load_index is jitcache._touching_load


@pytest.mark.parametrize("mode", ["merged", "unrecorded"])
def test_a_kernel_is_keyed_by_the_sources_the_process_runs(tmp_path, mode):
    """A process runs pkg.deep v1; the disk goes to v2 (a merge in the shared checkout); then the kernel
    compiles (inlining v1). It is v1's (recorded at import), or this process's own (the import predates
    the recording): never stored as v2's, where every later v2 checkout would load it."""
    cache = tmp_path / "numba"
    _tree(tmp_path / "t", 1)
    assert _run(tmp_path / "t", cache, mode) == (10, 0)  # v1 runs (nothing cached yet)
    assert _run(tmp_path / "t", cache) == (20, 0)  # v2 on disk: compiled for v2, not v1's kernel
    assert _run(tmp_path / "t", cache) == (20, 1)


def test_a_just_loaded_kernel_survives_gc(tmp_path, monkeypatch):
    """A load touches its index (APFS moves atime only when older than mtime; numba replaces files)."""
    from source import jitdir  # noqa: PLC0415
    cache = tmp_path / "numba"
    _tree(tmp_path / "t", 1)
    _run(tmp_path / "t", cache)
    old = time.time() - 30 * 86400
    for f in cache.rglob("*"):
        os.utime(f, (old, old))
    assert _run(tmp_path / "t", cache) == (10, 1)  # loaded: touched
    monkeypatch.setattr(jitdir, "ROOT_DIR", cache)
    assert jitdir.gc(14) == 0
    for f in cache.rglob("*"):
        os.utime(f, (old, old))
    assert jitdir.gc(14) == 1 and not list(cache.glob("*/pkg/own.py/*"))


def test_the_toolchain_settings_separate_the_kernels(monkeypatch):
    """A bounds-checked build must not load an unchecked kernel."""
    from source import jitdir  # noqa: PLC0415
    plain = jitdir.toolchain()
    monkeypatch.setenv("NUMBA_BOUNDSCHECK", "1")
    assert jitdir.toolchain() != plain
    monkeypatch.delenv("NUMBA_BOUNDSCHECK")
    monkeypatch.setenv("NUMBA_NUM_THREADS", "3")  # not the code's: the same directory
    assert jitdir.toolchain() == plain


