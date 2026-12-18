"""RtDaemonProcess: what a daemon that dies at start leaves the caller (#1470)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from host.rtclient.conn import RtDaemonProcess, RtError


def _daemon(tmp_path: Path, body: str) -> Path:
    """A stand-in for sp2-daemon: a shell script given the daemon's arguments ($2 is --sock's path)."""
    script = tmp_path / "sp2-daemon"
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_a_daemon_that_exits_at_start_names_its_own_last_words_in_the_error(tmp_path: Path) -> None:
    """#1470: the land gate saw `exited prematurely with code 1` and nothing else, so the cause was lost. The error carries the
    tail of what the daemon wrote to stderr."""
    binary = _daemon(tmp_path, "echo 'starting' >&2\necho 'config: unknown field adoptable' >&2\nexit 1")
    with pytest.raises(RtError) as err:
        RtDaemonProcess(binary, "/dev/null", tmp_path / "rig.json", startup_timeout_s=5.0)
    assert "code 1" in str(err.value)
    assert "config: unknown field adoptable" in str(err.value)


def test_a_running_daemons_stderr_still_reaches_the_hubs_stderr(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """The tail is kept beside the stream, not instead of it: what the daemon writes once up still lands in the hub's log."""
    binary = _daemon(tmp_path, ': > "$2"\necho "rt-tick: SCHED_FIFO refused" >&2\nsleep 5')
    proc = RtDaemonProcess(binary, "/dev/null", tmp_path / "rig.json", startup_timeout_s=5.0)
    try:
        seen, deadline = "", time.monotonic() + 2.0
        while "SCHED_FIFO refused" not in seen and time.monotonic() < deadline:
            time.sleep(0.01)
            seen += capfd.readouterr().err
        assert "SCHED_FIFO refused" in seen, "the daemon's stderr never reached the hub's stderr"
    finally:
        proc.close()
