"""Pack offload-drive files as `<rel>.gz`, keeping their identity: the ledger's sha256 is the hash of the CONTENT, so a packed file is the same record in
a smaller encoding (`core.storage.locate(rel)` finds `<rel>.gz` and says `encoding="gzip"`; `storage.read_bytes(rel)` decompresses it; the raw link log's
reader `host.link.linklog.segments` already reads `.raw.<n>.gz`).

    python -m core.storepack [--apply] [--min-age-days 7] [--glob 'links/*.raw.*' ...]   (dry run unless --apply; run where the drive is mounted)

A file is replaced only when (1) the state dir does not hold it (the live writer and the mirror never meet it), (2) it has not changed for the age
given, (3) its content hash is on the ledger or is added to the offload RETAINED.sha256 first, (4) the packed copy, read back from the drive,
decompresses to the same sha256 as the original, (5) the original is removed last. Any failure leaves the original in place. gzip, not zstd:
measured on a 32 MiB link segment 4.75x at level 6 against 5.45x for zstd -3 (3 GB apart on the 117 GB in question), and the reader, the live
writer and the standard library already speak it."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import shutil
import time
from pathlib import Path

from core import paths, storage

LEVEL = 6
DEFAULT_GLOBS = ("links/*.raw.*", "links/*.pin*")
CHUNK = 1 << 20


def _sha(open_fn, path: Path) -> str:
    h = hashlib.sha256()
    with open_fn(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def pack_one(offload: Path, rel: str, ledger: dict[str, str]) -> tuple[int, int]:
    """Pack `offload/rel` -> `offload/rel.gz`; returns (bytes before, bytes after). Raises on any mismatch, leaving the original untouched."""
    src, dst = offload / rel, offload / f"{rel}.gz"
    part = dst.with_name(dst.name + ".part")
    before = src.stat().st_size
    sha = _sha(open, src)
    if rel in ledger and ledger[rel] != sha:
        raise ValueError(f"{rel}: content hash {sha} differs from the ledger's {ledger[rel]}: not packed")
    if rel not in ledger:  # the ledger first: from here on the hash of this content is on record
        with open(offload / "RETAINED.sha256", "a", encoding="utf-8") as led:
            led.write(f"{sha}  {rel}\n")
            led.flush()
            os.fsync(led.fileno())
    with open(src, "rb") as a, gzip.open(part, "wb", compresslevel=LEVEL) as b:
        shutil.copyfileobj(a, b, CHUNK)
    if _sha(gzip.open, part) != sha:
        part.unlink()
        raise ValueError(f"{rel}: the packed copy does not read back to the same content: original kept")
    os.replace(part, dst)
    src.unlink()
    return before, dst.stat().st_size


def candidates(state: Path, offload: Path, globs: tuple[str, ...], min_age_days: float) -> list[str]:
    now = time.time()
    out = []
    for g in globs:
        for p in sorted(offload.glob(g)):
            rel = p.relative_to(offload).as_posix()
            if p.suffix in (".gz", ".part") or not p.is_file() or p.stat().st_size == 0 or (state / rel).exists():  # (an empty file has nothing to pack)
                continue
            if now - p.stat().st_mtime < min_age_days * 86400:
                continue
            out.append(rel)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="pack offload-drive files as .gz under the same content hash (dry run unless --apply)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--min-age-days", type=float, default=7.0)
    ap.add_argument("--glob", action="append")
    ap.add_argument("--limit", type=int, default=0, help="at most this many files (0: all)")
    a = ap.parse_args()
    state, offload = paths.state_dir(), storage.offload_root()
    if offload is None or not offload.is_dir():
        raise SystemExit("the offload disk is not mounted: run this where it is (felix)")
    rels = candidates(state, offload, tuple(a.glob or DEFAULT_GLOBS), a.min_age_days)
    if a.limit:
        rels = rels[: a.limit]
    ledger = storage.ledger(state, offload)
    total_before = total_after = failed = 0
    for i, rel in enumerate(rels, 1):
        if not a.apply:
            total_before += (offload / rel).stat().st_size
            continue
        try:
            b, z = pack_one(offload, rel, ledger)
            total_before, total_after = total_before + b, total_after + z
        except (OSError, ValueError) as e:
            failed += 1
            print(f"FAIL {rel}: {e}", flush=True)
        if i % 50 == 0:
            print(f"{i}/{len(rels)}  {total_before / 1e9:.1f} -> {total_after / 1e9:.1f} GB", flush=True)
    verb = "packed" if a.apply else "would pack"
    print(f"{verb} {len(rels) - failed} files, {total_before / 1e9:.1f} GB" + (f" -> {total_after / 1e9:.1f} GB" if a.apply else "") + f", {failed} failed")


if __name__ == "__main__":
    main()
