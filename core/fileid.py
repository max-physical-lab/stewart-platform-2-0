"""core/fileid.py: a file's identity for a cache (inode, mtime_ns, size): a cached parse of a file is reused while its identity holds.

A file rewritten by durable.replace_file has a new inode; one written in place moves its mtime; an unchanged file keeps all three.
None: no file."""

from __future__ import annotations

import os
from pathlib import Path


def identity(path: Path) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)
