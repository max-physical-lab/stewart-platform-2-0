"""The listed-path cache of the strict gate (#498): a listed path that passed strict keeps its pass while nothing its check reads changes.

basedpyright's diagnostics for a file come from that file, the modules it imports (transitively: source/closure.py), the parent packages'
__init__ files, the pyright configuration (pyproject.toml), the lock (the installed packages and the checker's version), the stubs
(typings/), the baseline (.basedpyright/) and the gate's own code. A key hashes all of them, so any change to one of them is a new key and
the path is checked again. Only passes are stored: a failing path is always checked and its messages shown.

    keys(paths) -> {path: key}      the key a pass of each path would be stored under now (None: the closure cannot be read: never cached)
    stale(keys) -> [path]           the paths without a stored pass under their key: the ones to check
    store(keys, passed)             after a run: store the passes whose key is unchanged since keys() (a file edited during the run is not)

The cache is this machine's, shared by every checkout: one empty file per passed key. A key names everything the check reads, so the
same key is the same answer in any worktree (kept in the checkout, each new one checked all the listed paths again: 1.65 GB). Deleting
it costs one full check.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from source import closure
from source.closure import imports

CACHE = Path.home() / ".cache" / "sp2-strict-passes"
KEEP_S = 14 * 86400  # a pass nothing has asked for this long is dropped
# what a pyright run reads outside the import closure: the project file (the config), the lock (the versions), the interpreter pin, the
# stubs and the baseline trees, and the code that makes the keys (this module, the gate, the closure reader)
INPUT_FILES = (
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "tools/strict_gate.py",
    "tools/strict_cache.py",
    "source/closure.py",
)
INPUT_TREES = ("typings", ".basedpyright")


def _digest(rel: str) -> str:
    """sha256 of a repo file's name and bytes, read now (never a memo: a store compares what the file is after the run)."""
    h = hashlib.sha256(rel.encode())
    h.update((ROOT / rel).read_bytes())
    return h.hexdigest()


def environment() -> str:
    """Everything a pyright run reads that is not a closure file, as one hash."""
    h = hashlib.sha256(f"basedpyright {metadata.version('basedpyright')} python {sys.version} {sys.platform}".encode())
    for rel in INPUT_FILES:
        h.update(_digest(rel).encode())
    for tree in INPUT_TREES:
        for p in sorted((ROOT / tree).rglob("*")):
            if p.is_file():
                h.update(_digest(p.relative_to(ROOT).as_posix()).encode())
    return h.hexdigest()


def _closure(path: str) -> list[str]:
    """The repo files `path` reads: its import closure and the package init module of every package on the way to each of them."""
    files = set(imports([path]))
    for f in list(files):
        parts = Path(f).parts
        for i in range(1, len(parts)):
            init = "/".join((*parts[:i], "__init__.py"))
            if (ROOT / init).is_file():
                files.add(init)
    return sorted(files)


def _checked(path: str) -> list[str]:
    """The .py files a listed entry checks: the file itself, or every .py under a listed directory (basedpyright checks all of them)."""
    if (ROOT / path).is_dir():
        return sorted(
            f.relative_to(ROOT).as_posix() for f in (ROOT / path).rglob("*.py") if "__pycache__" not in f.parts
        )
    return [path]


def keys(paths: list[str]) -> dict[str, str | None]:
    """{path: key}: the key a pass of each path would be stored under now. None when its closure cannot be read (a syntax error, an
    unreadable file): such a path is always checked. The import graph is read fresh (source/closure.py memoizes it per process: cleared
    here)."""
    closure._direct.cache_clear()
    env = environment()
    out: dict[str, str | None] = {}
    for p in paths:
        try:
            files = sorted({f for c in _checked(p) for f in _closure(c)})
            h = hashlib.sha256(env.encode())
            h.update(p.encode())
            for f in files:
                h.update(_digest(f).encode())
        except (SyntaxError, ValueError, OSError):  # a file gone mid-read included: never cached, so never a stale pass
            out[p] = None
            continue
        out[p] = h.hexdigest()
    return out


def stale(current: dict[str, str | None]) -> list[str]:
    """The paths with no stored pass under their current key: the ones to check (in the order given). A pass found is marked as used."""
    missing = []
    for p, k in current.items():
        try:
            if k is None:
                raise FileNotFoundError
            os.utime(CACHE / k)
        except FileNotFoundError:
            missing.append(p)
    return missing


def store(before: dict[str, str | None], passed: list[str]) -> None:
    """After a run that passed `passed`: store each whose key is unchanged since keys() (a file edited during the run gives it a new key
    now, so it is not stored), and drop the passes unused for KEEP_S."""
    checkable = {p: k for p in passed if (k := before.get(p)) is not None}
    if not checkable:
        return
    after = keys(list(checkable))
    CACHE.mkdir(parents=True, exist_ok=True)
    for p, k in checkable.items():
        if after[p] == k:
            (CACHE / k).touch()
    old = time.time() - KEEP_S
    for f in CACHE.iterdir():
        try:
            if f.stat().st_mtime < old:
                f.unlink()
        except FileNotFoundError:  # another lint dropped it first
            pass
