"""RtDaemonProcess: what a daemon that dies at start leaves the caller (#1470). RtClient: what one that reads nothing does."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from core import durable
from host.rtclient.conn import RtClient, RtDaemonProcess, RtError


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


def test_the_daemon_config_is_written_through_the_one_atomic_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1677: the spawn config is a whole document written through `core.durable.replace_file` like every other whole-document
    write in the repo, not a bare `write_text`; the daemon still reads the same JSON."""
    calls: list[tuple[Path, bytes]] = []
    real = durable.replace_file

    def spy(path: str | Path, data: bytes, **kwargs: Any) -> None:
        calls.append((Path(path), bytes(data)))
        real(path, data, **kwargs)

    monkeypatch.setattr(durable, "replace_file", spy)
    seen = tmp_path / "seen.json"
    body = (
        f'sock="$2"\nwhile [ $# -gt 0 ]; do if [ "$1" = "--config" ]; then cat "$2" > {seen}; fi; shift; done\n'
        ': > "$sock"\nsleep 5'
    )  # (the stand-in copies the config it was given to `seen`, then opens the socket its caller waits for)
    binary = _daemon(tmp_path, body)
    config = {"addr": [1, 2, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1]}
    proc = RtDaemonProcess(binary, "/dev/null", tmp_path / "rig.json", config=config, startup_timeout_s=5.0)
    try:
        assert [p.name for p, _ in calls] == ["config.json"]
        assert json.loads(calls[0][1]) == config
        assert json.loads(seen.read_text()) == config
    finally:
        proc.close()


def test_a_daemon_that_reads_nothing_ends_the_connection_and_holds_no_sender_up() -> None:
    """The sender has the lock a Stop needs (host/served/orders.py): what the socket does not take is told there and then, to it, to who waits for an
    answer and to the host's loop. It used to wait 2 s."""
    longest = 0.0
    with tempfile.TemporaryDirectory(prefix="sp2-", dir="/tmp") as d, socket.socket(socket.AF_UNIX) as daemon:
        daemon.bind(f"{d}/s")
        daemon.listen(1)
        client = RtClient(Path(d) / "s")
        asked = client.begin_rpc("hold")
        with pytest.raises(RtError, match="does not read"):
            for _ in range(100_000):
                began = time.monotonic()
                try:
                    client.send_pose_target([0.0] * 6, 0.05)
                finally:
                    longest = max(longest, time.monotonic() - began)
        assert longest < 1.0 and not client.connected
        with pytest.raises(RtError, match="does not read"):
            asked.wait()
        for t in threading.enumerate():
            if t.name == "rt-ipc-rx":
                t.join(5.0)
        assert "does not read" in str(client.rx_error)
