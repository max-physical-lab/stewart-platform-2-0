"""Whether the Rust real-time daemon is used (`SP2_RTCORE`), and which binary it is (#1383)."""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from core import paths

_STAMPED: dict[tuple[str, int, int], str] = {}  # (path, mtime_ns, size) -> the key its stamp names; known keys only
started: Binary | None = (
    None  # the daemon the hub resolved at its start (start()); a status of a hub with no daemon of its own reads it
)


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


def enabled(kind: str = "", found: Binary | None = None) -> bool:
    """Whether this hub's choice is the rtcore daemon. `found`: the daemon to judge by (a REAL start's own resolution), else the hub's record."""
    raw = os.environ.get("SP2_RTCORE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    return (
        True
        if raw in {"1", "true", "yes", "on"}
        else (kind == "real" and (found if found is not None else reported()).present)
    )


def _ask(root: str, cache: str, *args: str) -> tuple[str, str]:
    """`sh deploy/build-rtcore.sh ARGS`, the one owner of the key, the cache layout and the stamp (rule 3).
    Returns (stdout, why): why names a failure and is "" when the script answered."""
    script = Path(root) / "deploy" / "build-rtcore.sh"
    if not script.is_file():
        return "", f"no {script}"
    try:
        done = subprocess.run(
            ["sh", str(script), *args],
            cwd=root,
            env={**os.environ, "SP2_RTCORE_CACHE": cache},
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "", str(exc)
    if done.returncode != 0:
        err = done.stderr.strip().splitlines()
        return "", (err[-1] if err else f"exit {done.returncode}")
    return done.stdout.strip(), ""


def _head_key(root: str, cache: str) -> tuple[str | None, str]:
    """HEAD's key, and why it could not be read ("" when it was). Asked afresh on every resolution: a failure is never kept (#1430)."""
    head, why = _ask(root, cache, "--hash")
    if why or not head:
        return None, why or "--hash printed no key"
    return head, ""


def _lookup(root: str, cache: str) -> tuple[str | None, Path | None, str]:
    """HEAD's key, and the cached binary for it, with why the lookup failed ("" when it did not). Asked afresh on every
    resolution: a resolution is rare (a REAL start, a startup line, a tool), and a failure is never kept (#1430)."""
    head, why = _head_key(root, cache)
    if head is None:
        return None, None, why
    cached, why = _ask(root, cache, "--bin")
    if why or not cached:
        return head, None, why or "--bin printed no path"
    return head, Path(cached), ""


def _stamped_key(root: str, cache: str, path: Path) -> str | None:
    """The key the build's stamp names, when it names this file's bytes (`--key-of`); None for a binary built by hand.
    Only a known key is kept: the stamp is written just after its binary, so an unknown answer is asked again."""
    try:
        st = path.stat()
    except OSError:  # removed since binary() looked: no stamp to name it by
        return None
    memo = (str(path), st.st_mtime_ns, st.st_size)
    if memo not in _STAMPED:
        key, why = _ask(root, cache, "--key-of", str(path))
        if not key or why:
            return None
        _STAMPED[memo] = key
    return _STAMPED[memo]


def _verified(root: str, cache: str, path: Path, head: str | None) -> tuple[str | None, str | None]:
    """The key a build's stamp names for its own bytes, and why the build is stale (None when it is HEAD's). One check for every
    source (rule 1): the env source and the cache are judged as the local build is, and a file's name never gives its key."""
    key = _stamped_key(root, cache, path)
    if head is None:
        return key, "stale (key unknown: HEAD's key could not be read)"
    if key is None:
        return key, "stale (key unknown: no stamp names this build)"
    if key != head:
        return key, f"stale (built for key {key}, HEAD is {head})"
    return key, None


def _runnable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _head_sha(root: str) -> str | None:
    """The checkout's commit, None outside git."""
    try:
        done = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def _record(
    source: str, path: Path, root: str, cache: str, head: str | None, *, cache_miss: str | None = None, why: str = ""
) -> Binary:
    """A resolved daemon's record, read now: nothing is kept across a resolution, so a rebuild or a moved HEAD shows at once."""
    sha = _head_sha(root)
    if not path.is_file():
        return Binary(source, path, False, cache_miss=cache_miss, lookup_why=why or None, sha=sha, launch_key=head)
    key, stale = _verified(root, cache, path, head)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return Binary(source, path, True, key, stale, cache_miss, why or None, sha, head, digest)


def binary() -> Binary:
    """The daemon a hub runs now (#1383): SP2_DAEMON_BIN, else the cached build for HEAD's key, else the local build.
    Every source is judged by the same stamp check (rule 1). A local build is named with its key and staleness. A cache with no
    runnable build for HEAD's key is a named miss, so the fallback to the local build is never silent (CLAUDE.md rule 13)."""
    root, cache = str(paths.ROOT), os.environ.get("SP2_RTCORE_CACHE", "")
    if named := os.environ.get("SP2_DAEMON_BIN"):
        head, _ = _head_key(root, cache)
        return _record("env", Path(named), root, cache, head)
    head, cached, why = _lookup(root, cache)
    if cached is not None and _runnable(cached):
        return _record("cache", cached, root, cache, head)
    release = paths.ROOT / "rtcore" / "target" / "release" / "sp2-daemon"
    debug = paths.ROOT / "rtcore" / "target" / "debug" / "sp2-daemon"
    path = release if release.is_file() else debug
    return _record("root", path, root, cache, head, cache_miss=head if cached is not None else None, why=why)


def start() -> Binary:
    """Resolve the daemon once, at the hub's start (host/server.py main): the record a status of a hub with no daemon of its own reads, so a status
    report asks nobody (#1383 rule 3). A machine that launches a daemon resolves again, at its launch (machsel), and reports that record."""
    global started
    started = binary()
    return started


def reported() -> Binary:
    """The daemon a status reports when no machine has launched one: the hub's start record; resolved now only where no hub started (a tool)."""
    return started if started is not None else binary()


def _describe(b: Binary) -> str:
    """One clause of the status (#1383): the daemon, its key, and each fault with the one command that clears it."""
    key = b.key or "unknown"
    if b.source == "env":
        text = f"the daemon is SP2_DAEMON_BIN {b.path} (key {key}{'' if b.present else ', missing'})"
    elif b.source == "cache":
        text = f"the daemon is the cached build {b.path} (key {key})"
    elif not b.present:
        text = f"the daemon is missing: no local build at {b.path}"
    elif b.stale:
        text = f"the daemon is the local build {b.path}, {b.stale}"
    else:
        text = f"the daemon is the local build {b.path} (key {key}, current)"
    if b.stale and b.source != "root":  # (a local build's staleness is in its clause above)
        text += f", {b.stale}"
    if b.cache_miss:
        text += f"; no runnable cached build for key {b.cache_miss}"
    if not b.present or b.stale or b.cache_miss:
        text += "; fix: sh deploy/build-rtcore.sh"
    return text


def _lookup_clause(b: Binary) -> str:
    """The failed cached-daemon lookup, named wherever the daemon is (#1383); "" when it did not fail."""
    return f"; the cached-daemon lookup failed ({b.lookup_why})" if b.lookup_why else ""


def daemon_bin() -> Path:
    """The daemon a hub would run now: binary().path."""
    return binary().path


def _daemon_clause(found: Binary | None) -> str:
    """The daemon as its record names it: the one a hub launched, else the one the hub resolved at its start."""
    b = reported() if found is None else found
    return f"{_describe(b)}{_lookup_clause(b)}"


def runner_reason(kind: str = "", found: Binary | None = None) -> str:
    """Why this hub runs its runner (#1285), and which daemon (#1383). The startup line and the status both say it.
    `found` is the daemon the hub launched; without it, the daemon is resolved now.
    SP2_RTCORE names the choice when set (0 is the Python runner by choice).
    When unset, a real hub takes the daemon it finds; an emulated hub runs Python."""
    raw = os.environ.get("SP2_RTCORE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return f"SP2_RTCORE={raw}: the Python runner by choice"
    if raw in {"1", "true", "yes", "on"}:
        return f"SP2_RTCORE={raw}: the Rust daemon; {_daemon_clause(found)}"
    if kind == "real":
        return f"no SP2_RTCORE: a real hub takes the daemon it finds; {_daemon_clause(found)}"
    return f"no SP2_RTCORE: the {kind or 'simulated'} hub runs the Python runner"


def runner(kind: str = "", found: Binary | None = None) -> tuple[str, str | None]:
    """The runner this hub uses, as the hub reports it (#1285): ('rtcore', the daemon's key), ('rtcore-missing', key)
    when the choice names a daemon that is not there, or ('python', None). The key is None when not known. `found`: as enabled()."""
    if not enabled(kind, found):
        return "python", None
    b = found if found is not None else reported()
    return ("rtcore" if b.present else "rtcore-missing"), b.key


def real_refusal() -> str | None:
    """Why a REAL session may not start on this runner, None when it may (#1346 A2).
    A REAL session runs on the rtcore daemon only. The refusal names the runner this module resolved, the daemon it
    looked for, the cache miss or failed lookup that left no daemon (CLAUDE.md rule 13), and the fix.
    Its wording is its own: runner_reason's unset text reads wrong here.
    It asks afresh, for the decision and the words alike: a build may have come since the hub started (the status keeps the hub's start record,
    which asks nobody), and a daemon that went since is refused (#1456)."""
    b = binary()
    label, _ = runner("real", b)
    if label == "rtcore":
        return None
    miss = f"; no runnable cached build for key {b.cache_miss}" if b.cache_miss else ""
    return (
        f"REAL refuses the {label} runner (daemon {b.path}{miss}{_lookup_clause(b)}): "
        "a REAL session runs on the rtcore daemon only. "
        "Build it with deploy/build-rtcore.sh, then source deploy/hooks/env.sh "
        "(or set SP2_RTCORE=1 SP2_DAEMON_BIN=<the built sp2-daemon>)."
    )
