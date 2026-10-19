"""Where the repo's numba kernels are cached: one directory per (toolchain,
module, closure key) under ROOT_DIR, shared by every checkout on this machine
(worktrees too). A key is a hash of the sources the module's import closure
runs (source/jitcache.py key), so the same sources load what any checkout
compiled, and different ones never share a directory (no index to thrash).
The toolchain: numba, llvmlite, numpy, Python, and every NUMBA_* setting
(BOUNDSCHECK, OPT, DEBUGINFO… change the code numba generates; a checked
build must not load an unchecked kernel). Stdlib only: tests/conftest.py asks
whether the plant's kernels are compiled without importing numba.

SP2_NUMBA_CACHE moves it (default ~/.cache/sp2-numba). A load touches its
index (source/jitcache.py), so `python -m source.jitdir gc [days]` drops what
no process loaded for that many days (default 14), never anything younger
than a minute (a directory mid-save)."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
from importlib.metadata import version
from pathlib import Path

ROOT_DIR = Path(os.environ.get("SP2_NUMBA_CACHE") or Path.home() / ".cache" / "sp2-numba")
QUIET = ("NUMBA_CACHE_DIR", "NUMBA_DEBUG_CACHE", "NUMBA_NUM_THREADS")  # settings that do not change the code


def toolchain() -> str:
    """The versions and settings a kernel's machine code depends on, as a directory name."""
    env = sorted((k, v) for k, v in os.environ.items() if k.startswith("NUMBA_") and k not in QUIET)
    yaml = Path(".numba_config.yaml")  # numba reads it from the working directory too
    h = hashlib.sha256(repr((env, yaml.read_bytes() if yaml.is_file() else b"")).encode()).hexdigest()[:8]
    v = sys.version_info
    return f"numba{version('numba')}-llvmlite{version('llvmlite')}-numpy{version('numpy')}-py{v[0]}{v[1]}-{h}"


TOOLCHAIN = toolchain()


def kernels(rel: str, key: str) -> Path:
    """The cache directory of the kernels module `rel` (repo-relative) at closure key `key`."""
    return ROOT_DIR / TOOLCHAIN / rel / key[:20]


def stamp(name: str, key: str) -> Path:
    """A marker that something keyed `key` was compiled (balance/jitcache.py's warm)."""
    return ROOT_DIR / TOOLCHAIN / "stamps" / f"{name}-{key[:20]}"


def gc(days: float = 14) -> int:
    """Drop the key directories and stamps no process used in `days`. Returns how many went."""
    now = time.time()
    cut, young = now - days * 86400, now - 60
    newest = lambda d: max([d.stat().st_mtime, *(f.stat().st_mtime for f in d.iterdir())])  # noqa: E731
    gone = 0
    for s in list(ROOT_DIR.glob("*/stamps/*")):
        if s.stat().st_mtime < cut:
            s.unlink()
            gone += 1
    leaves = [d for d in ROOT_DIR.glob("*/**/*") if d.is_dir() and d.name != "stamps"
              and not any(c.is_dir() for c in d.iterdir())]  # a module's key directories
    for d in leaves:
        if newest(d) < min(cut, young):
            shutil.rmtree(d)
            gone += 1
    return gone


if __name__ == "__main__":
    if sys.argv[1:2] != ["gc"]:
        sys.exit("usage: python -m source.jitdir gc [days]")
    print(gc(float(sys.argv[2]) if len(sys.argv) > 2 else 14), "removed from", ROOT_DIR)
