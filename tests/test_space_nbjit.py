"""space/nbjit.py fresh: numba's cache checks only a kernel's own file, so
every space kernel's cache is dropped when any source compiling one changes
(nbtree's kernels inline nbfall's rest), and kept while none does."""

from __future__ import annotations

from space.nbjit import fresh


def test_a_change_to_any_kernel_source_drops_every_kernel_cache(tmp_path):
    (tmp_path / "a.py").write_text("@njit()\ndef f(): pass\n")
    (tmp_path / "b.py").write_text("from .a import f  # njit kernels inlined\n")
    (tmp_path / "plain.py").write_text("x = 1\n")
    cache = tmp_path / "__pycache__"
    cache.mkdir()
    cached = [cache / "a.f-1.py313.nbi", cache / "a.f-1.py313.1.nbc", cache / "b.g-2.py313.nbi"]
    fresh(tmp_path)  # no stamp: whatever is there is of unknown sources
    assert not any(c.exists() for c in cached)
    for c in cached:
        c.write_bytes(b"")
    fresh(tmp_path)
    (tmp_path / "plain.py").write_text("x = 2\n")  # compiles no kernel
    fresh(tmp_path)
    assert all(c.exists() for c in cached)
    (tmp_path / "b.py").write_text("from .a import f  # njit kernels inlined, changed\n")
    fresh(tmp_path)
    assert not any(c.exists() for c in cached)
