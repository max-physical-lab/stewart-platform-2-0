"""`--shard i/k`: this run does every k-th job of the tool's job list, starting at the i-th (0 ≤ i < k).

The convention of the heavy tools (balance/montecarlo.py, host/limits.py, host/battery.py), so a scheduler can split one
into k runs on k boxes or fill the gaps of a box. A shard writes `<name>.<i>-of-<k>.json` next to where the whole run
writes `<name>.json` (and no figure, no Markdown: they are the merge's); `uv run python tools/shardmerge.py <dir>` reads
the k files, refuses an incomplete or mixed set, and writes what the whole run writes. Jobs are dealt round-robin
(items[i::k]), so shards get a mix of the list's cheap and dear jobs; each tool's job list is deterministic and does not
depend on k (Monte Carlo trials are drawn before the split): the k shards together are the whole run.

    uv run python -m balance.montecarlo -n 1000 --shard 2/8 -o design/out/limits/mc
"""

from __future__ import annotations

import argparse
from typing import TypeVar

T = TypeVar("T")
Shard = tuple[int, int]


def parse(v: str) -> Shard:
    """An argparse type: "i/k" with 0 ≤ i < k."""
    try:
        i, k = (int(x) for x in v.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{v!r}: want i/k, e.g. 0/4") from None
    if not 0 <= i < k:
        raise argparse.ArgumentTypeError(f"{v!r}: want 0 <= i < k")
    return i, k


def add(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--shard", type=parse, default=None, metavar="i/k",
                    help="run every k-th job from the i-th (0 <= i < k); writes <name>.i-of-k.json for tools/shardmerge.py")


def take(items: list[T], shard: Shard | None) -> list[T]:
    return items if shard is None else items[shard[0]::shard[1]]


def name(stem: str, shard: Shard | None) -> str:
    """The file a run writes: `stem.json`, or `stem.i-of-k.json` for a shard."""
    return f"{stem}.json" if shard is None else f"{stem}.{shard[0]}-of-{shard[1]}.json"


def suffix(shard: Shard | None) -> str:
    return "" if shard is None else f"_s{shard[0]}of{shard[1]}"
