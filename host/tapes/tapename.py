"""A tape's file names: what a recording is written as and what older ones are. A leaf module: the reader (lineio), the MCAP writer and the
recording's paths (host/served/runbundle.py tape_file) read them."""

from __future__ import annotations

from pathlib import Path

MCAP = ".mcap"
SUFFIX = ".tape.mcap"  # what a recording is written as
OLD_SUFFIX = ".tape.jsonl.gz"  # a recording from before MCAP: read, never written


def stem_of(path: str | Path) -> str:
    """The recording's name in a tape file's name (x.tape.mcap, x.tape.jsonl.gz, x.jsonl)."""
    return Path(path).name.removesuffix(MCAP).removesuffix(".gz").removesuffix(".jsonl").removesuffix(".tape")


def run_files(directory: str | Path) -> list[str]:
    """A script run's files in `directory` (host/tapes/tape.py RunWriter: run-*.mcap; run-*.jsonl before #1046), by name."""
    d = Path(directory)
    return sorted(str(p) for p in (*d.glob("run-*.mcap"), *d.glob("run-*.jsonl")))
