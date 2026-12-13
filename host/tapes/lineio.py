"""The one line iterator of a tape, whatever file holds it: MCAP (.mcap, host/tapes/mcaptape.py: what a recording is written as) or `sp2.tape/1`
JSON lines (.jsonl, .gz: recordings from before MCAP, and the crank rig's).

uv run python -m host.tapes.lineio SRC DST.mcap    a tape rewritten as MCAP (SRC is read, never changed; an existing DST is refused)"""

from __future__ import annotations

import argparse
import gzip
import json
from collections.abc import Iterator
from pathlib import Path

from host.tapes.tapename import MCAP


def lines(path: str | Path) -> Iterator[dict]:
    """The tape's lines as dicts, one at a time (the file is open while they are read)."""
    if str(path).endswith(MCAP):
        from host.tapes import mcaptape  # lazy: the hub reads no MCAP file, so it does not load the mcap package

        yield from mcaptape.lines(path)
        return
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt") as f:
        for ln in f:
            if ln.strip():
                yield json.loads(ln)


def convert(source: str | Path, dest: str | Path) -> Path:
    from host.tapes import mcaptape  # lazy: as in `lines`

    return mcaptape.write(Path(dest), lines(source))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="a tape rewritten as MCAP")
    ap.add_argument("source")
    ap.add_argument("dest")
    a = ap.parse_args(argv)
    print(convert(a.source, a.dest))


if __name__ == "__main__":
    main()
