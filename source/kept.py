"""source/kept.py: a product made once per signature on this machine, for every checkout on it (#737).

A producer names its files (or directories), what its result is a function of (`signature`) and how to make them; a later producer
with the same signature takes the kept ones instead of measuring again (each checkout otherwise spent minutes on the same file). The float
platform is always part of the signature, and each checkout still records its own provenance. SP2_PRODUCT_CACHE moves the cache
(default ~/.cache/sp2-products); SP2_REMAKE=1 makes again and keeps the new result."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from core import durable
from source import float_env

KEEP = 8  # signatures kept per product, the newest used
WHOLE = ".whole"  # written last: an entry without it was left by a maker that died


def _lock(path: Path, product: str):
    """The signature's lock, held until closed: one maker at a time; the others wait and then take what it made."""
    f = open(path, "w")
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:  # (said each time: tools/stages.py kills a stage that is silent and idle)
            print(f"{product}: another process is making this signature; waiting", file=sys.stderr, flush=True)
            time.sleep(30)


def prune(cache: Path) -> None:
    """The KEEP newest used entries of `cache` stay."""
    for old in sorted((p for p in cache.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP:]:
        shutil.rmtree(old, ignore_errors=True)
        old.with_name(f"{old.name}.lock").unlink(missing_ok=True)


def _copy(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        durable.replace_file(dst, src.read_bytes(), fullsync=False)


def make(product: str, files: Sequence[Path], signature: Callable[[], object], build: Callable[[], object]) -> bool:
    """`files`, copied from what this machine kept for this signature (True), else written by `build` (False) and kept, unless the
    signature changed while it ran."""
    cache = Path(os.environ.get("SP2_PRODUCT_CACHE") or Path.home() / ".cache/sp2-products") / product
    cache.mkdir(parents=True, exist_ok=True)

    def key() -> str:
        return hashlib.sha256(json.dumps([signature(), float_env.key()], sort_keys=True).encode()).hexdigest()

    k = key()
    entry = cache / k
    with _lock(cache / f"{k}.lock", product):
        if (entry / WHOLE).is_file() and not os.environ.get("SP2_REMAKE"):
            for f in files:
                _copy(entry / f.name, f)
            os.utime(entry)
            print(f"{product}: taken from {entry} (the same signature was made before; SP2_REMAKE=1 makes it again)", file=sys.stderr)
            return True
        build()
        if key() == k:  # (nothing it reads changed while it ran)
            shutil.rmtree(entry, ignore_errors=True)
            entry.mkdir()
            for f in files:
                _copy(f, entry / f.name)
            durable.replace_file(entry / WHOLE, b"", fullsync=False)
            prune(cache)
    return False
