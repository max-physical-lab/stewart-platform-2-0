"""Whether the Rust real-time daemon is used (`SP2_RTCORE`), and which binary it is (#1383)."""

from __future__ import annotations

import functools
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from core import paths

_STAMPED: dict[tuple[str, int, int], str] = {}  # (path, mtime_ns, size) -> the key its stamp names; known keys only


@dataclass(frozen=True)
class Binary:
    """The daemon a hub runs (#1383): its source, the key it was built for, and whether a local build is HEAD's."""

    source: str  # "env" (SP2_DAEMON_BIN), "cache" (the cached build for HEAD's key) or "root" (the local build)
    path: Path
    present: bool
    key: str | None  # None when not known: a local build with no stamp, or a daemon name without the sp2-daemon- prefix
    stale: str | None  # root only: why a local build is not HEAD's; None when it is, and for env and cache


def enabled(kind: str = "") -> bool:
    raw = os.environ.get("SP2_RTCORE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    return True if raw in {"1", "true", "yes", "on"} else (kind == "real" and daemon_bin().is_file())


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


@functools.lru_cache(maxsize=None)
def _lookup(root: str, cache: str) -> tuple[str | None, Path | None, str]:
    """HEAD's key and the cached binary for it, with why the lookup failed ("" when it did not).
    Memoized per process: a hub runs the daemon it started with, and status asks often."""
    head, why = _ask(root, cache, "--hash")
    if why:
        return None, None, why
    cached, why = _ask(root, cache, "--bin")
    return head or None, (Path(cached) if cached else None), why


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


def _choose() -> tuple[str, Path]:
    """Which binary a hub runs, by source: SP2_DAEMON_BIN; else the cached one for HEAD's key; else the local build."""
    if env_bin := os.environ.get("SP2_DAEMON_BIN"):
        return "env", Path(env_bin)
    _, cached, _ = _lookup(str(paths.ROOT), os.environ.get("SP2_RTCORE_CACHE", ""))
    if cached is not None and cached.is_file() and os.access(cached, os.X_OK):
        return "cache", cached
    release = paths.ROOT / "rtcore" / "target" / "release" / "sp2-daemon"
    debug = paths.ROOT / "rtcore" / "target" / "debug" / "sp2-daemon"
    return "root", (release if release.is_file() else debug)


def _name_key(path: Path) -> str | None:
    """The key in a daemon's name (`sp2-daemon-<key>`); None for any other name."""
    return path.name.removeprefix("sp2-daemon-") if path.name.startswith("sp2-daemon-") else None


def binary() -> Binary:
    """The daemon a hub runs, with its source, key and staleness (#1383).

    Only a local build can be stale: the cached one is HEAD's by construction, and SP2_DAEMON_BIN is the
    operator's choice, reported as it is."""
    source, path = _choose()
    present = path.is_file()
    if source != "root":
        return Binary(source, path, present, _name_key(path), None)
    root, cache = str(paths.ROOT), os.environ.get("SP2_RTCORE_CACHE", "")
    head, _, _ = _lookup(root, cache)
    key = _stamped_key(root, cache, path) if present else None
    stale = None
    if present and head is None:
        stale = "stale (key unknown: HEAD's key could not be read)"
    elif present and key is None:
        stale = "stale (key unknown: no stamp names this build)"
    elif present and key != head:
        stale = f"stale (built for key {key}, HEAD is {head})"
    return Binary(source, path, present, key, stale)


def _describe(b: Binary) -> str:
    """One clause of the status (#1383): the daemon, its key, and what is wrong with it."""
    key = b.key or "unknown"
    if b.source == "env":
        return f"the daemon is SP2_DAEMON_BIN {b.path} (key {key}{'' if b.present else ', missing'})"
    if b.source == "cache":
        return f"the daemon is the cached build {b.path} (key {key})"
    if not b.present:
        return f"the daemon is missing: no cached build, and no local build at {b.path}"
    if b.stale:
        return f"the daemon is the local build {b.path}, {b.stale}; fix: sh deploy/build-rtcore.sh"
    return f"the daemon is the local build {b.path} (key {key}, current)"


def _lookup_note() -> str:
    """A failed cached-daemon lookup, named in the status and the startup line (#1383).
    The hub then runs the local build. Empty when the lookup did not fail, or SP2_DAEMON_BIN names the daemon."""
    if os.environ.get("SP2_DAEMON_BIN"):
        return ""
    _, _, why = _lookup(str(paths.ROOT), os.environ.get("SP2_RTCORE_CACHE", ""))
    if not why:
        return ""
    return f"; the cached-daemon lookup failed ({why}), so daemon_bin() falls back to the local build"


def daemon_bin() -> Path:
    """The daemon a hub runs: SP2_DAEMON_BIN, else the cached one for HEAD's key, else the local build."""
    return _choose()[1]


def runner_reason(kind: str = "") -> str:
    """Why this hub runs the runner it runs (#1285), and which daemon (#1383).
    The startup line and the status both say it. An explicit SP2_RTCORE names the choice (0 is the Python runner
    by choice); without it a real hub takes the daemon it finds, and an emulated hub runs Python."""
    raw = os.environ.get("SP2_RTCORE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return f"SP2_RTCORE={raw}: the Python runner by choice"
    if raw in {"1", "true", "yes", "on"}:
        return f"SP2_RTCORE={raw}: the Rust daemon; {_describe(binary())}{_lookup_note()}"
    if kind == "real":
        return f"no SP2_RTCORE: a real hub takes the daemon it finds; {_describe(binary())}{_lookup_note()}"
    return f"no SP2_RTCORE: the {kind or 'simulated'} hub runs the Python runner"


def runner(kind: str = "") -> tuple[str, str | None]:
    """The runner this hub uses, as the hub reports it (#1285): ('rtcore', the daemon's key), ('rtcore-missing', key)
    when the choice names a daemon that is not there, or ('python', None). The key is None when not known."""
    if not enabled(kind):
        return "python", None
    b = binary()
    return ("rtcore" if b.present else "rtcore-missing"), b.key


def real_refusal() -> str | None:
    """Why a REAL session may not start on this runner, None when it may (#1346 A2).
    A REAL session runs on the rtcore daemon only. The refusal names the runner this module resolved, the daemon it
    looked for, and the fix (CLAUDE.md rule 13). Its wording is its own; runner_reason's unset text reads wrong here."""
    label, _ = runner("real")
    if label == "rtcore":
        return None
    return (
        f"REAL refuses the {label} runner (daemon {daemon_bin()}): a REAL session runs on the rtcore daemon only. "
        "Build it with deploy/build-rtcore.sh, then source deploy/hooks/env.sh "
        "(or set SP2_RTCORE=1 SP2_DAEMON_BIN=<the built sp2-daemon>)."
    )
