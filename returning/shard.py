"""`--shard i/k` for the Return studies: the job list split k ways (every k-th from i), each shard its own
output (`suffix`); the shards' rows together are the whole run (returning/pairs.py globs them)."""

from __future__ import annotations

import argparse


def parse(s: str | None) -> tuple[int, int] | None:
    if s is None:
        return None
    try:
        i, k = (int(x) for x in s.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"--shard {s!r}: want i/k") from None
    if not 0 <= i < k:
        raise argparse.ArgumentTypeError(f"--shard {s!r}: want 0 ≤ i < k")
    return i, k


def add(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--shard", type=parse, default=None, help="i/k: only jobs i, i+k, … (own output file)")


def take(jobs: list, shard: tuple[int, int] | None) -> list:
    return jobs if shard is None else jobs[shard[0]::shard[1]]


def suffix(shard: tuple[int, int] | None) -> str:
    return "" if shard is None else f"_s{shard[0]}of{shard[1]}"
