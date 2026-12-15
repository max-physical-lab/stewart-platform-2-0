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
