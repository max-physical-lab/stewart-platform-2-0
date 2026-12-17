"""Whether the Rust real-time daemon is used (`SP2_RTCORE`) and where its binary is."""

from __future__ import annotations

import os
from pathlib import Path

from core import paths


def enabled(kind: str = "") -> bool:
    raw = os.environ.get("SP2_RTCORE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    return True if raw in {"1", "true", "yes", "on"} else (kind == "real" and daemon_bin().is_file())


def daemon_bin() -> Path:
    if env_bin := os.environ.get("SP2_DAEMON_BIN"):
        return Path(env_bin)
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
