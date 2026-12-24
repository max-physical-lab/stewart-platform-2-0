"""vision/camd_uds.py: the ball head's socket on a fake camera (no camera, no felix): the protocol lines, monotonic stamps, the
profile going to ball on a subscription and back to board on the last one leaving, and the refusal while recording."""

from itertools import pairwise
import json
import os
import socket
import tempfile
import threading
import time

import pytest

from tests.test_camd import FakeSrc, frame
from tests.waiting import holds_within
from vision import camd, camd_uds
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


def subscribe(path: str):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(path)
    s.sendall(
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
    assert json.loads(rd.readline()) == {"op": "error", "why": "recording"}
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
