"""Whether the Rust real-time daemon is used (`SP2_RTCORE`) and where its binary is."""

from __future__ import annotations

import functools
import os
import subprocess
from pathlib import Path

from core import paths


def enabled(kind: str = "") -> bool:
    raw = os.environ.get("SP2_RTCORE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    return True if raw in {"1", "true", "yes", "on"} else (kind == "real" and daemon_bin().is_file())


@functools.lru_cache(maxsize=None)
def _cached_bin(root: str, cache: str) -> Path | None:
    """The cached daemon for HEAD's key, as `deploy/build-rtcore.sh --bin` names it.
    The script is the one implementation of the key and the cache layout; Python repeats
    neither. Memoized per process: a hub runs the daemon it started with, and status asks
    often. A failed lookup (no script, no git, no HEAD:rtcore) is None; the caller falls through."""
    script = Path(root) / "deploy" / "build-rtcore.sh"
    if not script.is_file():
        return None
    try:
        done = subprocess.run(
            ["sh", str(script), "--bin"],
            cwd=root,
            env={**os.environ, "SP2_RTCORE_CACHE": cache},
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = done.stdout.strip()
    return Path(line) if done.returncode == 0 and line else None


def daemon_bin() -> Path:
    """SP2_DAEMON_BIN; else the executable cached for HEAD's key; else the local build (release, then debug)."""
    if env_bin := os.environ.get("SP2_DAEMON_BIN"):
        return Path(env_bin)
    cached = _cached_bin(str(paths.ROOT), os.environ.get("SP2_RTCORE_CACHE", ""))
    if cached is not None and cached.is_file() and os.access(cached, os.X_OK):
        return cached
    release = paths.ROOT / "rtcore" / "target" / "release" / "sp2-daemon"
    return release if release.is_file() else (paths.ROOT / "rtcore" / "target" / "debug" / "sp2-daemon")


def runner_reason(kind: str = "") -> str:
    """Why this hub runs the runner it runs (#1285): the startup line and the status both say it. An explicit SP2_RTCORE names the choice (0
    is the Python runner by choice); without it a real hub takes the daemon when one is cached, and an emulated hub runs Python."""
    raw = os.environ.get("SP2_RTCORE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return f"SP2_RTCORE={raw}: the Python runner by choice"
    if raw in {"1", "true", "yes", "on"}:
        return f"SP2_RTCORE={raw}: the Rust daemon"
    if kind == "real":
        return "no SP2_RTCORE: a real hub takes the daemon when one is cached"
    return f"no SP2_RTCORE: the {kind or 'simulated'} hub runs the Python runner"


def runner(kind: str = "") -> tuple[str, str | None]:
    """The runner this hub uses, as the hub reports it (#1285): ('rtcore', the daemon's cache key), ('rtcore-missing', key) when the choice
    names a daemon that is not there, or ('python', None)."""
    if not enabled(kind):
        return "python", None
    bin_ = daemon_bin()
    key = bin_.name.removeprefix("sp2-daemon-")
    return ("rtcore" if bin_.is_file() else "rtcore-missing"), key


def real_refusal() -> str | None:
    """Why a REAL session may not start on this runner, None when it may (#1346 A2): a REAL session runs on the rtcore daemon only. The
    refusal names the runner this module resolved, the daemon it looked for, and the fix (CLAUDE.md rule 13). Its wording is its own:
    runner_reason's unset branch reads wrong inside a refusal."""
    label, _ = runner("real")
    if label == "rtcore":
        return None
    return (
        f"REAL refuses the {label} runner (daemon {daemon_bin()}): a REAL session runs on the rtcore daemon only. "
        "Build it with deploy/build-rtcore.sh, then source deploy/hooks/env.sh "
        "(or set SP2_RTCORE=1 SP2_DAEMON_BIN=<the built sp2-daemon>)."
    )
