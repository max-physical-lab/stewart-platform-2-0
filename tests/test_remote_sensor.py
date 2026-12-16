"""vision/remote.py: RemoteSensor against a fake camd socket (no camera): frames in order with camd's stamp, a dead camd raises at the
next update, the px map, and a clock jump re-anchors (the shared Anchor)."""

from itertools import pairwise
import json
import os
import socket
import tempfile
import threading
import time

import numpy as np
import pytest

from vision.detect import DetectorSpec
from vision.remote import RemoteSensor
from tests.waiting import holds_within, wait_until


class FakeCamd:
    """Serves one subscriber: the `ok` line, then each script item: a frame dict (one line), "hb" (a heartbeat line),
    "close" (the socket closed), or "silent" (nothing more). The socket stays open unless the script says "close": a socket that
    closed by being dropped at the script's end raced the test for its last frames (#1024)."""

    def __init__(self, script, pace: float = 0.01):
        self.path = os.path.join(tempfile.mkdtemp(), "camd.sock")
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(1)
        self.script, self.pace = list(script), pace
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        conn, _ = self.srv.accept()
        self.conn = conn  # (kept: open for as long as the fake is)
        conn.makefile("rb").readline()  # the subscription
        conn.sendall(json.dumps({"op": "ok", "info": {"size": [1280, 960]}, "clock": "monotonic"}).encode() + b"\n")
        for item in self.script:
            if item == "close":
                conn.close()
                return
            if item == "silent":
                return
            line = {"op": "hb", "mono": time.monotonic()} if item == "hb" else item
            conn.sendall((json.dumps(line) + "\n").encode())
            time.sleep(self.pace)


def frames(n: int, start: float | None = None, px=(100.0, 50.0)) -> list[dict]:
    t0 = time.monotonic() if start is None else start
    return [
        {
            "k": i,
            "t": t0 + 0.01 * i,
            "ready": t0 + 0.01 * i,
            "px": list(px),
            "d_px": 20.0,
            "conf": 0.9,
            "mode": "track",
            "drop_q": 0,
            "drop_drv": 0,
        }
        for i in range(n)
    ]


def sensor(fake: FakeCamd, **kw) -> RemoteSensor:
    """A sensor on `fake`. No line timeout to speak of: the fake shares this process, so a stalled test stalls its "camd" too."""
    return RemoteSensor(fake.path, DetectorSpec(), 650.0, 1280, 960, **{"queue_max": 64, "dead_after": 30.0, **kw})


def collect(s: RemoteSensor, n: int) -> list:
    out: list = []

    def all_in() -> bool:
        out.extend(s.update())
        return len(out) >= n

    holds_within(all_in, interval=0.002)  # (awake seconds: a paused or starved process is not a lost frame)
    return out


def stops(s: RemoteSensor) -> None:
    with pytest.raises(RuntimeError, match="camera stopped"):
        wait_until(lambda: not s.update() and False, what="the sensor's error")


def test_frames_in_order_with_camd_stamp():
    fake = FakeCamd(frames(30), pace=0.003)
    s = sensor(fake)
    got = collect(s, 30)
    assert len(got) == 30, (s.n, s.error)
    t = [f.t for f in got]
    assert all(b >= a for a, b in pairwise(t))  # exposure order
    assert all(f.ready >= f.t for f in got)
    assert all(f.px is not None and f.d_px == 20.0 for f in got)
    assert s.report()["frames"] == 30 and s.stamp == "camd"
    s.stop()


def test_dead_camd_raises_at_next_update():
    fake = FakeCamd(frames(5) + ["close"])
    s = sensor(fake)
    stops(s)
    assert s.error == "camd closed the socket"
    s.stop()


def test_a_silent_camd_is_dead_after_the_line_timeout():
    fake = FakeCamd(frames(3) + ["silent"])
    s = sensor(fake, dead_after=0.3)
    stops(s)
    assert "no line from camd for 0.3 s" in (s.error or "")
    s.stop()


def test_px_map_applied():
    fake = FakeCamd(frames(3, px=(10.0, 20.0)), pace=0.003)
    s = sensor(fake, px_map=lambda p: p + np.array([1000.0, 0.0]))
    got = collect(s, 3)
    assert len(got) == 3 and np.allclose(got[0].px, [1010.0, 20.0])
    s.stop()


def test_clock_jump_reanchors():
    """The host's clock moves by 1 s after the third frame: the shared Anchor re-anchors once (as VisionSensor does)."""
    calls = [0]

    def clock():
        calls[0] += 1
        return time.monotonic() + (0.0 if calls[0] <= 3 else 1.0)

    fake = FakeCamd(frames(6), pace=0.005)
    s = sensor(fake, clock=clock)
    collect(s, 6)
    assert s.report()["reanchored"] == 1
    s.stop()


def test_camd_is_told_a_spot_in_its_own_pixels():
    """#630: the host's pixels are camd's through the pixel map; the spot goes back in camd's."""
    a, b = socket.socketpair()
    s = RemoteSensor.__new__(RemoteSensor)  # (the send alone: no subscription, no reader thread)
    s.sock, s.px_map = a, lambda px: px + np.array([2.0, -1.0])
    s.spot(np.array([102.0, 49.0]), 40.0)
    a.close()
    with b.makefile("rb") as rd:
        assert [json.loads(line) for line in rd] == [{"op": "spot", "px": [100.0, 50.0], "d": 40.0}]
    b.close()


def test_a_spot_is_sent_where_the_lens_has_it_not_one_pixel_map_step_off():
    """#666: `2 px - map(px)` undoes a translation only; a lens's radial map is off by pixels at the edge, past STILL_PX."""
    a, b = socket.socketpair()
    centre = np.array([640.0, 360.0])

    def lens(raw):  # (camd's pixels to the host's: the measured lens's size of error at the edge)
        d = raw - centre
        return centre + d * (1 + 0.04 * float(d @ d) / 640.0**2)

    s = RemoteSensor.__new__(RemoteSensor)
    s.sock, s.px_map = a, lens
    at = np.array([1200.0, 650.0])
    s.spot(lens(at), 40.0)
    a.close()
    with b.makefile("rb") as rd:
        (sent,) = [json.loads(line) for line in rd]
    b.close()
    assert np.hypot(*(np.array(sent["px"]) - at)) < 0.05
