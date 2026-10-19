"""numba's cache keyed to a module's whole import closure (source/jitcache.py):
a change to a module a kernel inlines drops the cached kernels (11e5002 changed
only nbfall and nbgeom, and the trees kept the old code)."""

from source import closure, jitcache


def test_trees_closure_reaches_what_they_inline():
    got = closure.imports(["space/nbtree.py"])
    assert {"space/nbgeom.py", "space/nbfall.py", "space/nbtri.py", "space/ik.py"} <= got
    assert {"space/nbtree.py", "space/nbgeom.py"} <= closure.imports(["space/nbprobe.py"])


def test_every_cached_kernel_module_is_fresh_keyed():
    """Every module whose kernels numba caches calls fresh(__file__)."""
    root = closure.ROOT
    for pkg in ("space", "balance"):
        for f in sorted((root / pkg).glob("*.py")):
            s = f.read_text()
            if "cache=True" in s or "from .ik import njit" in s or "@njit" in s:
                assert "fresh(__file__)" in s, f"{f.relative_to(root)}: compiled kernels without fresh(__file__)"


def test_a_dependency_change_drops_the_owner_cache(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    (pkg / "__pycache__").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "dep.py").write_text("K = 1\n")
    (pkg / "own.py").write_text("from .dep import K\n")
    monkeypatch.setattr(closure, "ROOT", tmp_path)
    monkeypatch.setattr(jitcache, "ROOT", tmp_path)
    closure._direct.cache_clear()
    cached = pkg / "__pycache__" / "own.f-1.py313.nbi"
    try:
        jitcache.fresh(str(pkg / "own.py"))
        cached.write_text("x")
        jitcache.fresh(str(pkg / "own.py"))
        assert cached.exists(), "unchanged sources: the cache kept"
        (pkg / "dep.py").write_text("K = 2\n")
        jitcache.fresh(str(pkg / "own.py"))
        assert not cached.exists(), "a dependency changed: the owner's cache dropped"
    finally:
        closure._direct.cache_clear()
