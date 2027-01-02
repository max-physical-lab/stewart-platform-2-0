"""RtDaemonProcess: what a daemon that dies at start leaves the caller (#1470). RtClient: what one that reads nothing does, and one that says nothing."""

from __future__ import annotations

import json
import select
import socket
import struct
import tempfile
import threading
import time
from copy import replace
from pathlib import Path
from typing import Any

import pytest

from hwc.ops import durable
from host.link.calmodel import IDENTITY
from host.rtclient import protocol as proto
from host.rtclient.conn import RtClient, RtDaemonProcess, RtError
from host.rtclient.daemonbin import Binary
from host.rtclient.daemonmachine import silence_s
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import Telemetry
from host.served.rtrun import RtRunner
from host.session.basicmodes import Follow
from tests.livestub import host_stub
from tests.manualclock import ManualClock
from tests.test_rtclient_telemetry_golden import GOLDEN
from tests.waiting import wait_until
from host.base.machines import STEWART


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
    """#1677: the spawn config is a whole document written through `hwc.ops.durable.replace_file` like every other whole-document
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
        client = RtClient(Path(d) / "s", STEWART.n)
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


class _Connected(RtMachine):
    """An opened machine on a socket the test sends frames down; `gate` holds the reader between two of them."""

    def __init__(self, sock: Path) -> None:
        super().__init__("stub", IDENTITY, Binary("env", Path("sp2-daemon"), present=False), clock=ManualClock())
        self.gate, self.frames = threading.Event(), 0
        self.gate.set()
        self._client = RtClient(sock, STEWART.n, self.take)

    def take(self, snap: Telemetry) -> None:
        self.gate.wait()
        self.handle_telemetry(snap)
        self.frames += 1


def test_a_daemon_that_says_nothing_is_a_lost_link_and_a_host_that_has_yet_to_read_it_is_not() -> None:
    """#2003: the last frame was served as the machine's state however old it was. Its age counts only where nothing newer lies unread: a hub that was held
    up for a second finds the daemon's frames there."""
    frame = proto.pack_frame(proto.KIND_BIN_TELEMETRY, bytes.fromhex(GOLDEN["hex"]))
    with tempfile.TemporaryDirectory(prefix="sp2-", dir="/tmp") as d, socket.socket(socket.AF_UNIX) as listener:
        listener.bind(f"{d}/s")
        listener.listen(1)
        m = _Connected(Path(d) / "s")
        assert m.client is not None
        daemon, _ = listener.accept()
        with daemon:
            m.handle_event({"event": "link_state", "up": True, "reason": ""})
            daemon.sendall(frame)
            wait_until(lambda: m.frames == 1, what="the first frame")
            quiet = silence_s(800.0)
            m.clock.sleep(quiet)
            said = m.status()
            assert m.lost is None and said.state != "fault"
            m.clock.sleep(0.001)
            assert m.lost == "sp2-daemon has said nothing for over 0.27 s" and m.qok == 0
            assert m.status().state == "fault"
            assert m.status().fault == f"link lost: {m.lost} (the G474 last said {said.state})"
            m.gate.clear()
            daemon.sendall(frame + frame)
            wait_until(m.client.unread, what="a frame the reader has not come to")
            assert m.lost is None and m.status().state == said.state
            m.gate.set()
            wait_until(lambda: m.frames == 3, what="the frames that lay there")
            assert not m.client.unread() and m.lost is None
            assert m.rx == 0, "reading the backlog did not advance the board's clock"
        m.client.close()


@pytest.mark.parametrize(
    ("age", "work", "interruption", "ttl"),
    [
        (0, 0, "", 0.050),
        (0, 0.020, "", 0.030),
        (0, 0.046, "", None),
        (0, 5, "", None),
        (0, 0.010, "stop", None),
        (0.265, 0.010, "", None),
        (5, 0, "pending", None),
        (5, 0, "applied", 0.050),
        (0, 0, "untimed", None),
    ],
)
def test_a_stream_target_expires_from_its_computation_on_the_applied_reads(
    age: float, work: float, interruption: str, ttl: float | None
) -> None:
    def pose(_t: float) -> list[float]:
        m.clock.sleep(work)
        if interruption == "stop":
            runner.stop_pending = lambda: True
        return [0.0] * 6

    with tempfile.TemporaryDirectory(dir="/tmp") as d, socket.socket(socket.AF_UNIX) as listener:
        listener.bind(f"{d}/s")
        listener.listen(1)
        m = _Connected(Path(d) / "s")
        assert m.client is not None
        daemon, _ = listener.accept()
        try:
            runner = RtRunner(host_stub(mode=Follow(pose)), m, m.clock)
            m.telemetry_cb = runner.on_telemetry
            m.handle_event({"event": "link_state", "up": True, "reason": ""})
            snap = proto.decode_telemetry(bytes.fromhex(GOLDEN["hex"]), STEWART.n)
            m.take(snap)
            runner.mirror_host()
            m.clock.sleep(age)
            if interruption in ("pending", "applied", "untimed"):
                stamp = float("nan") if interruption == "untimed" else snap.link_s + age
                m.take(replace(snap, ticks=snap.ticks + 1, link_s=stamp))
                if interruption != "pending":
                    runner.mirror_host()
            runner.orders.step()
            assert bool(select.select([daemon], [], [], 0)[0]) == (ttl is not None)
            assert bool(runner.host.asked) == (ttl is not None)
            if ttl is not None:
                daemon.settimeout(1)
                target = proto.read_frame(daemon)
                assert target is not None and target[0] == proto.KIND_BIN_POSE
                assert struct.unpack("<7d", target[1])[-1] == pytest.approx(ttl)
        finally:
            m.client.close()
            daemon.close()
