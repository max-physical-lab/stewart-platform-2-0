"""Measure this checkout's stale small tables again (source/renewal.py): `uv run python -m tools.renew`. One at a time on this machine; a
table another machine has measured for the same inputs is taken instead (tools/products_made.py)."""

from __future__ import annotations

import fcntl
import sys
from pathlib import Path

from core import paths
from source import assetsfresh
from tools import products_made

LOCK = Path.home() / ".cache/sp2-renew.lock"


def main() -> int:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            products_made.take(paths.ASSETS)
        except (OSError, RuntimeError) as e:  # the origin did not answer: measured here
            print(f"renew: no shared table: {e}", file=sys.stderr)
        return assetsfresh.run(assetsfresh.repair, "fresh")


if __name__ == "__main__":
    sys.exit(main())
