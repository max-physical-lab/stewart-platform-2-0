"""Where the repo's numba kernels are cached: one directory per (numba version,
module, closure key) under ROOT_DIR, shared by every checkout on this machine
(worktrees too). A key is a hash of the module's whole import closure as it is
on disk (source/jitcache.py key), so the same sources load what any checkout
compiled, and different ones never share a directory (no index to thrash).
Stdlib only: tests/conftest.py asks whether the plant's kernels are compiled
without importing numba (balance/jitcache.py compiled).

SP2_NUMBA_CACHE moves it (default ~/.cache/sp2-numba). Old versions are not
removed here: `python -m source.jitdir gc [days]` drops the directories not
used for that many days (default 14)."""

from __future__ import annotations

import os
import shutil
import sys
import time
from importlib.metadata import version
from pathlib import Path

ROOT_DIR = Path(os.environ.get("SP2_NUMBA_CACHE") or Path.home() / ".cache" / "sp2-numba")
NUMBA = version("numba")


def kernels(rel: str, key: str) -> Path:
    """The cache directory of the kernels module `rel` (repo-relative) at closure key `key`."""
    return ROOT_DIR / NUMBA / rel / key[:20]


def stamp(name: str, key: str) -> Path:
    """A marker that something keyed `key` was compiled (balance/jitcache.py's warm)."""
    return ROOT_DIR / NUMBA / "stamps" / f"{name}-{key[:20]}"


def gc(days: float = 14) -> int:
    """Drop the key directories and stamps not touched in `days` (numba rewrites an index on every
    new compile only, so the age is the newest file's). Returns how many went."""
    cut, gone = time.time() - days * 86400, 0
    used = lambda p: max(p.stat().st_atime, p.stat().st_mtime)  # noqa: E731
    for s in list(ROOT_DIR.glob("*/stamps/*")):
        if used(s) < cut:
            s.unlink()
            gone += 1
    leaves = [d for d in ROOT_DIR.glob("*/**/*") if d.is_dir() and d.name != "stamps"
              and not any(c.is_dir() for c in d.iterdir())]  # a module's key directories
    for d in leaves:
        files = list(d.iterdir())
        if not files or max(used(f) for f in files) < cut:
            shutil.rmtree(d)
            gone += 1
    return gone


if __name__ == "__main__":
    if sys.argv[1:2] != ["gc"]:
        sys.exit("usage: python -m source.jitdir gc [days]")
    print(gc(float(sys.argv[2]) if len(sys.argv) > 2 else 14), "removed from", ROOT_DIR)
