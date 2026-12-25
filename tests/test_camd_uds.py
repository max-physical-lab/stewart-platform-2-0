"""vision/camd_uds.py: the ball head's socket on a fake camera (no camera, no felix): the protocol lines, monotonic stamps, the
profile going to ball on a subscription and back to board on the last one leaving, and the refusal while recording."""

from itertools import pairwise
import json
import logging
import os
import socket
import tempfile
import threading
import time

import pytest

from core.cpuuse import Cpu
from tests.test_camd import FakeSrc, frame
from tests.waiting import holds_within
from vision import camd, camd_seconds, camd_uds
from vision.sensor import VisionSensor
from vision.target import Target


class Endless(FakeSrc):
    """A camera that never runs dry: a frame every 10 ms until closed."""

    def __init__(self):
        super().__init__()
        self.i = 0

    def read(self, want=None):
        if self.stop.is_set():
            return None
        time.sleep(0.01)
        self.i += 1
        return frame(self.i)


@pytest.fixture
def sock(tmp_path, monkeypatch):
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    d = camd.Camd(lambda p: Endless(), Target())
    path = os.path.join(tempfile.mkdtemp(), "camd.sock")  # short: AF_UNIX paths are capped near 104 bytes
    threading.Thread(target=camd_uds.UdsServer(d, path).serve, daemon=True).start()
    assert holds_within(lambda: os.path.exists(path))
    yield d, path
    d.src.close()


def subscribe(path: str, f: float | str = 650.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(path)
    s.sendall(
        json.dumps(
            {
                "op": "subscribe",
                "head": "ball",
                "spec": {},
                "f": f,
                "center": [640, 480],
                "stamp_lag": 0.0,
                "queue": 16,
            }
        ).encode()
        + b"\n"
    )
    return s, s.makefile("rb")


def test_whoever_finds_the_socket_file_is_let_in(tmp_path, monkeypatch):
    """The server's thread loses the CPU before it listens (#1980): the file is not at its name until then. The file an earlier camd left there
    (nobody listens on it) is replaced."""
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    path, real = os.path.join(tempfile.mkdtemp(), "camd.sock"), os.chmod

    def slow(p, mode):
        real(p, mode)
        time.sleep(0.3)

    monkeypatch.setattr(camd_uds.os, "chmod", slow)
    server = camd_uds.UdsServer(camd.Camd(lambda p: Endless(), Target()), path)
    threading.Thread(target=server.serve, daemon=True).start()
    assert holds_within(lambda: os.path.exists(path))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(path)
    assert os.stat(path).st_mode & 0o777 == 0o600 and os.listdir(os.path.dirname(path)) == ["camd.sock"]
    left = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    left.bind(old := path + "2")
    left.close()
    server = camd_uds.UdsServer(server.camd, old)
    threading.Thread(target=server.serve, daemon=True).start()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        assert holds_within(lambda: s.connect_ex(old) == 0)
    server.camd.src.close()


def test_subscribe_streams_frames_with_monotonic_stamps(sock):
    d, path = sock
    s, rd = subscribe(path)
    first = json.loads(rd.readline())
    assert first["op"] == "ok" and first["clock"] == "monotonic" and "size" in first["info"]
    ts = []
    for _ in range(60):
        msg = json.loads(rd.readline())
        if msg.get("op") == "hb":
            continue
        assert set(msg) >= {"k", "t", "ready", "px", "d_px", "conf", "mode", "det_ms", "drop_q", "drop_drv", "drop_tap"}
        assert msg["ready"] >= msg["t"]
        ts.append(msg["t"])
    assert len(ts) >= 20 and all(b >= a for a, b in pairwise(ts))
    assert d.profile == "ball"
    rd.close()
    s.close()


def test_the_ball_stream_stays_while_anybody_reads_it_and_goes_with_the_last_one(sock):
    """One of the three asks for what camd cannot read (its answer is an error): it holds nothing."""
    d, path = sock
    (one, rd1), (two, rd2) = subscribe(path), subscribe(path)
    assert json.loads(rd1.readline())["op"] == json.loads(rd2.readline())["op"] == "ok"
    bad, rd3 = subscribe(path, f="none")
    assert json.loads(rd3.readline())["op"] == "error"
    rd1.close()
    one.close()
    assert holds_within(lambda: len(d.taps) == 2) and d.profile == "ball"  # (the board head's tap, and the one left)
    for end in (rd2, two, rd3, bad):
        end.close()
    assert holds_within(lambda: d.profile == "board" and len(d.taps) == 1)


def seconds(caplog) -> list[dict]:
    return [r.jl_fields for r in caplog.records if getattr(r, "jl_event", None) == "ball_second"]


def test_while_the_ball_head_is_read_the_log_says_how_the_frames_came_and_what_the_machine_gave(
    sock, monkeypatch, caplog
):
    """#1971. The machine's part: readings of 0.5 s on a core, 0.4 of it on a fast one at 2.5 GHz and 0.1 at 1.5, 0.1 waiting, 2 G instructions apart."""
    readings = iter(range(1000))

    def read() -> Cpu:
        k = next(readings)
        return Cpu(0.5 * k, 0.4 * k, 0.1 * k, 1.15e9 * k, 1e9 * k, 2e9 * k)

    monkeypatch.setattr(camd_seconds.cpuuse, "counters", lambda: read)
    monkeypatch.setattr(camd_seconds.cpuuse, "thermal", lambda: lambda: 2)
    monkeypatch.setattr(camd_seconds.cpuuse, "allowed", lambda: lambda: 5)
    monkeypatch.setattr(camd_seconds, "EVERY_S", 0.3)
    caplog.set_level(logging.INFO, "vision.camd")
    _, path = sock
    s, rd = subscribe(path)
    told, rows = 0, []
    while len(rows) < 3:
        told += "k" in json.loads(rd.readline())
        rows = [r for r in seconds(caplog) if r["frames"] > 1]
    assert sum(r["frames"] for r in rows) <= told + 20, (rows, told)
    for r in rows:
        assert r["fast_share"] == 0.8 and r["fast_ghz"] == 2.5 and r["slow_ghz"] == 1.5, r
        assert r["heat"] == 2 and r["cores_allowed"] == 5, r
        assert r["cores"] <= round(0.5 / 0.3, 2) and r["ginstr"] == pytest.approx(4 * r["cores"], abs=0.1), r
        assert r["wait"] == pytest.approx(r["cores"] / 5, abs=0.011), r
        assert r["gap_ms"] >= 5 and 0 < r["det_cpu_ms"] <= r["det_ms"] + 0.1 <= r["det_max_ms"] + 0.1, r
    rd.close()
    s.close()
    assert holds_within(lambda: not any(t.name == "ball-seconds" for t in threading.enumerate()), 5.0)


def test_a_second_without_a_frame_says_so_and_the_hole_shows_when_it_ends(sock, monkeypatch, caplog):
    d, path = sock
    monkeypatch.setattr(camd_seconds, "EVERY_S", 0.2)
    caplog.set_level(logging.INFO, "vision.camd")
    s, rd = subscribe(path)
    assert holds_within(lambda: any(r["frames"] for r in seconds(caplog)))
    go, read = threading.Event(), d.src.read
    monkeypatch.setattr(d.src, "read", lambda *a, **k: go.wait(10) and read(*a, **k))
    assert holds_within(lambda: seconds(caplog)[-1]["frames"] == 0)
    assert not {"gap_ms", "det_ms"} & set(seconds(caplog)[-1])
    go.set()
    assert holds_within(lambda: seconds(caplog)[-1]["frames"] > 0)
    assert max(r.get("gap_ms", 0) for r in seconds(caplog)) >= 190
    rd.close()
    s.close()


def test_last_unsubscribe_returns_to_board_profile(sock):
    d, path = sock
    s, rd = subscribe(path)
    json.loads(rd.readline())
    assert d.profile == "ball"
    rd.close()
    s.close()  # both: the makefile holds the descriptor open
    assert holds_within(lambda: d.profile == "board", 3.0)


def test_a_subscription_is_refused_while_recording(sock, tmp_path):
    d, path = sock
    assert d.record("rec", "plate", 60)["ok"]
    s, rd = subscribe(path)
    assert json.loads(rd.readline()) == {"op": "error", "why": "recording: stop it first"}
    s.close()
    d.stop()


def test_a_video_keeps_the_ball_profile_when_its_subscriber_leaves_and_board_returns_when_it_ends(sock):
    """#1180 (REAL vid1168-20261214t183257z: a 761 ms hole, then 30 fps instead of 120): the last subscriber leaving mid-video must not reopen
    the camera; the board profile it asked for is taken when the video ends."""
    d, path = sock
    s, rd = subscribe(path)
    json.loads(rd.readline())
    assert d.profile == "ball" and d.record("vid", "video", 60)["ok"]
    gen = d.gen
    rd.close()
    s.close()
    assert not holds_within(
        lambda: d.profile != "ball" or d.gen != gen, 1.0
    )  # (the camera was not reopened: the old code did, within ms)
    assert d.home == "board"  # (the leave was heard, and its ask kept for the video's end)
    d.stop("video")
    assert d.profile == "board" and d.home is None


def test_the_hosts_spot_reaches_the_sensor(sock, monkeypatch):
    """#630: `{"op":"spot"}` sent after the subscription, in two pieces."""
    heard: list[tuple] = []
    monkeypatch.setattr(VisionSensor, "spot", lambda self, px, d: heard.append((px, d)))
    _, path = sock
    s, rd = subscribe(path)
    json.loads(rd.readline())
    line = json.dumps({"op": "spot", "px": [12.5, 40.0], "d": 80.0}).encode() + b"\n"
    s.sendall(line[:9])
    s.sendall(line[9:])
    assert holds_within(lambda: heard == [([12.5, 40.0], 80.0)], 5.0), heard
    rd.close()
    s.close()


def test_a_line_that_arrives_in_pieces_is_whole_when_read_and_two_in_one_chunk_are_two():
    """camd_uds.incoming: the client's lines without waiting; the part of a line stays in `got` for the next call."""
    a, b = socket.socketpair()
    try:
        got = bytearray()
        b.sendall(b'{"op":"spot","px":[1,2]}\n{"op":"sp')
        assert holds_within(lambda: select_readable(a))
        assert list(camd_uds.incoming(a, got)) == [{"op": "spot", "px": [1, 2]}] and bytes(got) == b'{"op":"sp'
        assert list(camd_uds.incoming(a, got)) == []  # nothing new: the piece waits
        b.sendall(b'ot","px":[3,4]}\n')
        assert holds_within(lambda: select_readable(a))
        assert list(camd_uds.incoming(a, got)) == [{"op": "spot", "px": [3, 4]}] and not got
    finally:
        a.close()
        b.close()


def select_readable(conn: socket.socket) -> bool:
    import select

    return bool(select.select([conn], [], [], 0)[0])


def test_the_hosts_lines_are_the_servers_lines():
    """vision/lines.py is the one writer: what remote.py and the server send is one JSON object and a newline."""
    from vision import lines

    a, b = socket.socketpair()
    try:
        lines.send(a, {"op": "hb", "mono": 1.5})
        assert b.recv(100) == b'{"op": "hb", "mono": 1.5}\n'
    finally:
        a.close()
        b.close()


@pytest.mark.parametrize("rel", ["vision/camd_uds.py", "vision/remote.py"])
def test_the_socket_lines_have_one_writer(rel):
    """vision/lines.py `send` is the only place a line goes onto camd's socket: the server's and the host's side speak one format (a writer
    inlined again in either would be a second one that can drift)."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / rel).read_text()
    assert "from .lines import send" in src and "sendall" not in src


def test_client_disconnect_does_not_raise_broken_pipe(sock):
    """#1223: when a subscriber closes the socket mid-pump, the server exits quietly instead of raising BrokenPipeError."""
    d, path = sock
    errs = []
    prev_hook = threading.excepthook
    threading.excepthook = lambda args: errs.append(args.exc_value)
    try:
        cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        assert holds_within(lambda: cli.connect_ex(path) == 0)
        cli.sendall(
            json.dumps(
                {
                    "op": "subscribe",
                    "head": "ball",
                    "spec": {},
                    "f": 650.0,
                    "center": [640, 480],
                    "stamp_lag": 0.0,
                    "queue": 16,
                }
            ).encode()
            + b"\n"
        )
        # Close peer right after subscribe so the pump hits BrokenPipeError on write.
        cli.close()
        assert holds_within(lambda: d.profile == "board")
        time.sleep(0.05)
        assert errs == []
    finally:
        threading.excepthook = prev_hook
