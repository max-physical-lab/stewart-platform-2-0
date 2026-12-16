"""What this process imported: each repo module's source bytes, hashed as the
loader compiled them (source/jitcache.py keys a kernel by them, not by the disk:
numba inlines the module in memory, and the disk can move on under a running
process — a merge or a pull in the shared checkout).

Recording starts when the `source` package is first imported. A repo module
imported before that, or one whose file changed while it was read, has no
record: `digest` then says None (unknown) if its file changed since this
process started, else the file's bytes (unchanged since before the import)."""

from __future__ import annotations

import hashlib
import os
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_ROOT = str(ROOT) + os.sep
_RECORDED: dict[str, str | None] = {}  # resolved path -> sha256 of the bytes compiled (None: changed while read)


def _process_start() -> float:
    try:
        import psutil
    except ImportError:  # no psutil: this import's time, later than the start (more unknowns, not fewer)
        return time.time()
    try:
        return psutil.Process().create_time()
    except (OSError, psutil.Error):  # a process psutil cannot read: the same fallback
        return time.time()


START = _process_start()
_get_code = SourceFileLoader.get_code


def _stat(p: str):
    st = os.stat(p)
    return st.st_mtime_ns, st.st_size


def _recording_get_code(self, fullname):
    """The loader's code, and the bytes it was compiled from (or from the .pyc they validate):
    read after it, kept only if the file's mtime and size did not move meanwhile."""
    path = self.get_filename(fullname)
    if not path.startswith(_ROOT):
        return _get_code(self, fullname)
    before = _stat(path)
    code = _get_code(self, fullname)
    try:
        data = Path(path).read_bytes()
        _RECORDED[str(Path(path).resolve())] = hashlib.sha256(data).hexdigest() if _stat(path) == before else None
    except OSError:
        _RECORDED[str(Path(path).resolve())] = None
    return code


def digest(path: Path) -> str | None:
    """sha256 of the source this process runs for `path`: recorded at its import, else the file's
    (not imported, or unchanged since before this process started); None when that cannot be known."""
    key = str(path.resolve())
    if key in _RECORDED:
        return _RECORDED[key]
    data = path.read_bytes()
    if os.stat(path).st_mtime >= START and key in _loaded():
        return None  # imported before the recording began, and changed since this process started
    return hashlib.sha256(data).hexdigest()


def _loaded() -> set[str]:
    return {
        str(Path(f).resolve()) for m in list(sys.modules.values()) if (f := getattr(m, "__file__", None))
    }  # (c) builtin modules have no file


if SourceFileLoader.get_code is not _recording_get_code:
    SourceFileLoader.get_code = _recording_get_code
