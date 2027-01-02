"""The record of the daemon a hub runs; the machine's repo resolves it (which binary, built from what)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Binary:
    """The daemon a hub runs (#1383): where it came from, the key it answers to, and what is wrong with it.
    A hub resolves it once, at launch, and keeps this record (RtMachine.binary); its status reports the record."""

    source: str  # "env" (SP2_DAEMON_BIN), "cache" (HEAD's key) or "root" (the local build)
    path: Path
    present: bool
    # key: the key the build's stamp names for its own bytes; None when no stamp does (never the file name)
    key: str | None = None
    # stale: why the build is not HEAD's; None when it is current or missing (a stale build still runs, and is named)
    stale: str | None = None
    cache_miss: str | None = None  # root only: HEAD's key, when the cache holds no runnable build for it
    lookup_why: str | None = None  # why the cached-daemon lookup failed; None when it did not
    # the launch record (#1383 rule 4): the checkout's commit and the key it needs when the daemon was resolved, and the digest of its bytes
    sha: str | None = None  # None outside git
    launch_key: str | None = (
        None  # HEAD's key at that moment (what a current daemon answers to); None when it could not be read
    )
    sha256: str | None = None  # None when the daemon is missing
