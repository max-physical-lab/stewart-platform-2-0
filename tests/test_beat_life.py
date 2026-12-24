"""The life of a ball stream whose openings are looked at and repeated (vision/uvc.py open_source, vision/camd.py, vision/camd_uds.py), with real camd, its
real socket and the hub's real subscriber on a camera that takes felix's times to open. The camera is one device: two openings at once are an error."""

from __future__ import annotations

import itertools
import json
import logging
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import numpy as np
import pytest

from host.served import realsensor
from tests.waiting import holds_within
from vision import camd, camd_http, camd_uds, uvc
from vision.detect import DetectorSpec
from vision.remote import SUBSCRIBE_S, RemoteSensor
from vision.source import CameraError, Grab, Source
from vision.target import Target

EVEN, BUNCHES = [1 / 120], [0.045, 0.0006, 0.0006, 0.0006, 0.0006, 0.0083, 0.0083]
QUIET, SLOW = (0.85, 0.65), (1.20, 0.89)  # s from the old stream's end to the new one's first frame, (board, ball): felix 12-25, usual and in its bad minutes
IMG = np.zeros((960, 1280), np.uint8)


class Device:
    """The camera: `beats` says of each fast opening whether its frames come in bunches; `fail` {opening number: exception}."""

    def __init__(self, times=QUIET, beats=(), fail=None):
        self.times, self.beats, self.fail = times, iter(beats), fail or {}
        self.lock = threading.Lock()
        self.open_now = self.most = self.fast = self.all = 0
        self.log: list[str] = []

    def __call__(self, _exposure, fps):
        with self.lock:
            self.all += 1
            n = self.all
            self.open_now += 1
            self.most = max(self.most, self.open_now)
            fast = fps >= 100
            self.fast += fast
            gaps = BUNCHES if fast and next(self.beats, False) else EVEN if fast else [1 / 30]
        time.sleep(self.times[fast])
        if n in self.fail:
            with self.lock:
                self.open_now -= 1
            raise self.fail[n]
        return Stream(self, gaps, fps)


class Stream(Source):
    def __init__(self, dev, gaps, fps):
        self.dev, self.fps, self.stop = dev, fps, threading.Event()
        self.info = {"size": [1280, 960], "fourcc": "MJPG", "fps": fps, "source": "usb:0"}
        self.gaps, self.t, self.i = itertools.cycle(gaps), time.monotonic(), 0

    def read(self, want=None):
        self.t += next(self.gaps)
        if self.stop.wait(max(0.0, self.t - time.monotonic())):
            return None
        self.i += 1
        return Grab(IMG if want is None or want() else None, self.t, None, self.i)

    def close(self):
        with self.dev.lock:
            if not self.stop.is_set():
                self.stop.set()
                self.dev.open_now -= 1


def serve(monkeypatch, tmp_path, dev, http=False):
    monkeypatch.setattr(uvc, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(uvc, "apply", lambda *_: time.sleep(0.08) or {"exposure_ms": 4.0})
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    rates = {"board": 30.0, "ball": 120.0, "calibration": 30.0}
    d = camd.Camd(lambda p: uvc.open_source(dev, 4.0, 160.0, rates[p]), Target())
    path = os.path.join(tempfile.mkdtemp(), "camd.sock")
    srv = camd_uds.UdsServer(d, path)
    threading.Thread(target=srv.serve, daemon=True).start()
    assert holds_within(lambda: socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).connect_ex(path) == 0)  # (#1980)
    assert holds_within(lambda: not [x for x in threading.enumerate() if x.name == "uds"])
    out = SimpleNamespace(d=d, path=path, srv=srv, dev=dev, url="")
    if http:
        h = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(d, threading.Semaphore(4)))
        h.daemon_threads = True
        threading.Thread(target=h.serve_forever, daemon=True).start()
        out.url = f"http://127.0.0.1:{h.server_address[1]}"
    return out


def hub(path):
    """The hub's sensor as a session has it, polled as the tick polls it."""
    s = realsensor.RealSensor(RemoteSensor(path, DetectorSpec(), 650.0, 1280, 960, lazy=True, queue_max=64), None, time.monotonic)
    over = threading.Event()

    def tick():
        while not over.wait(0.005):
            s.poll()
            if s.fault is not None:
                s.unlinger()

    threading.Thread(target=tick, daemon=True, name="tick").start()
    s.over = over
    return s


def quiet(c, timeout=12.0):
    """camd at rest: nobody subscribed, the board stream, one camera, no thread of a subscriber."""
    ok = holds_within(
        lambda: c.srv.subs == 0
        and c.d.profile == "board"
        and not c.srv.lock.locked()
        and not c.d.profile_lock.locked()
        and c.dev.open_now == 1
        and c.d.taps == [c.d.board_tap]
        and not [t for t in threading.enumerate() if t.name in ("ball-seconds", "uds")],
        timeout,
    )
    return ok, (c.srv.subs, c.d.profile, c.dev.open_now, len(c.d.taps), sorted(t.name for t in threading.enumerate()))


@pytest.mark.parametrize("after", ["rest", "a trial"])
@pytest.mark.parametrize("times", [QUIET, SLOW], ids=["quiet", "slow"])
@pytest.mark.parametrize("bunched", [0, 1, 2, 3, 4])
def test_a_trial_gets_the_camera_or_a_reason_and_the_next_one_gets_it(monkeypatch, tmp_path, times, bunched, after):
    c = serve(monkeypatch, tmp_path, Device(times, [False] * (after != "rest") + [True] * bunched))
    s = hub(c.path)
    if after != "rest":
        first = s.hold()
        assert s.wait_ready() is None
        first.release()
        assert holds_within(lambda: c.d.profile == "board")  # (its reopening has begun)
    t0 = time.monotonic()
    hold = s.hold()
    why = s.wait_ready()
    took = time.monotonic() - t0
    print(f"TOOK after={after} times={times} bunched={bunched} s={took:.2f} ok_s={s.sensor.timing} why={why} openings={c.dev.fast}")
    if why is None:
        assert s.sensor.info["reopened"] == min(bunched, uvc.REOPENS)
        assert c.dev.open_now == 1
    else:
        assert took < realsensor.READY_S + 0.5
    hold.release()
    t0 = time.monotonic()
    hold = s.hold()
    second = s.wait_ready()
    print(f"NEXT after={after} times={times} bunched={bunched} s={time.monotonic() - t0:.2f} why={second}")
    hold.release()
    if second is not None:
        hold = s.hold()
        assert s.wait_ready() is None
        hold.release()
    s.over.set()
    s.close()
    ok, how = quiet(c)
    assert ok, how
    assert c.dev.most == 1 and c.d.dead is None


@pytest.mark.parametrize("leave", [0.05, 0.4, 0.9, 1.3, 1.9, 2.6, 3.3])
def test_a_subscriber_that_leaves_while_the_camera_is_opened_again_leaves_nothing(monkeypatch, tmp_path, caplog, leave):
    caplog.set_level(logging.INFO, "vision.camd")
    c = serve(monkeypatch, tmp_path, Device(QUIET, [True] * (uvc.REOPENS + 1)))
    s = hub(c.path)
    hold = s.hold()
    time.sleep(leave)
    hold.release()
    other = hub(c.path)
    second = other.hold()
    assert other.wait_ready(12.0) is None
    n = other.frames
    assert holds_within(lambda: other.frames >= n + 100, 5.0) and c.d.profile == "ball"
    second.release()
    for x in (s, other):
        x.over.set()
        x.close()
    ok, how = quiet(c)
    assert ok, how
    assert c.dev.most == 1 and c.d.dead is None


def get(url, timeout=6.0, method="GET"):
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=timeout) as r:
            code, body = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read()
    return time.monotonic() - t0, code, body


def test_camd_answers_the_hub_while_it_opens_again_and_again(monkeypatch, tmp_path):
    c = serve(monkeypatch, tmp_path, Device(SLOW, [True] * (uvc.REOPENS + 1)), http=True)
    s = hub(c.path)
    assert holds_within(lambda: c.d.seq > 0)
    hold = s.hold()
    assert holds_within(lambda: c.d.profile == "ball")
    worst: dict[str, float] = {}
    codes: dict[str, set] = {}
    while c.d.profile_lock.locked():
        for p in ("/status", f"/detections?since={c.d.seq}&wait=0.02", "/snap"):
            dt, code, _ = get(c.url + p)
            k = p.split("?")[0]
            worst[k] = max(worst.get(k, 0), dt)
            codes.setdefault(k, set()).add(code)
    print("ANSWERS while opening", {k: round(v, 3) for k, v in worst.items()}, codes)
    assert worst["/status"] < 0.9 and worst["/detections"] < 1.0 and worst["/snap"] < 1.9
    assert codes["/status"] == {200} and codes["/detections"] == {200} and codes["/snap"] == {200}
    assert s.wait_ready() is None or s.sensor.open_error
    hold.release()
    s.over.set()
    s.close()
    assert quiet(c)[0]


@pytest.mark.parametrize("ask", ["/record?name=a&mode=plate&seconds=3", "/record?name=b&mode=video&seconds=3", "/profile?name=board", "/profile?name=calibration", "/stop"])
def test_what_is_asked_of_camd_meanwhile_waits_for_it_and_camd_goes_home_after(monkeypatch, tmp_path, ask):
    c = serve(monkeypatch, tmp_path, Device(QUIET, [True] * (uvc.REOPENS + 1)), http=True)
    s = hub(c.path)
    hold = s.hold()
    assert holds_within(lambda: c.d.profile == "ball")
    time.sleep(0.3)
    try:
        dt, code, body = get(c.url + ask, timeout=5.0, method="POST")
    except OSError as e:
        dt, code, body = 5.0, 0, repr(e).encode()
    why = s.wait_ready()
    time.sleep(0.5)
    n = s.frames
    time.sleep(1.0)
    print(f"ASK {ask} s={dt:.2f} code={code} {body[:120]} trial why={why} profile={c.d.profile} fps={s.frames - n} rec={c.d.recording()}")
    hold.release()
    s.over.set()
    s.close()
    get(c.url + "/stop", method="POST")
    ok, how = quiet(c)
    if not ok and c.d.profile == "calibration":
        get(c.url + "/profile?name=board", method="POST")
        ok, how = quiet(c)
    assert ok, how


def test_a_film_that_ends_under_the_next_trial_leaves_it_its_camera(monkeypatch, tmp_path):
    """A trial's film is stopped a moment after its camera is let go; the next trial has the camera by then."""
    c = serve(monkeypatch, tmp_path, Device(QUIET), http=True)
    s = hub(c.path)
    hold = s.hold()
    assert s.wait_ready() is None
    assert get(c.url + "/record?name=v&mode=video&seconds=30", method="POST")[1] == 201
    hold.release()
    assert holds_within(lambda: c.srv.subs == 0)
    hold = s.hold()
    assert s.wait_ready() is None
    get(c.url + "/stop?mode=video", method="POST")
    time.sleep(1.5)
    n = s.frames
    time.sleep(1.0)
    print(f"FILM profile={c.d.profile} fps={s.frames - n} state={s.state} fault={s.fault}")
    assert c.d.profile == "ball" and s.fault is None
    hold.release()
    s.over.set()
    s.close()
    assert quiet(c)[0]


@pytest.mark.parametrize("seed", range(6))
def test_any_order_of_trials_looks_and_reads_leaves_one_camera_at_home(monkeypatch, tmp_path, seed):
    r = random.Random(seed)
    dice = random.Random(seed + 100)
    dev = Device((0.25, 0.2), (dice.random() < 0.5 for _ in itertools.count()))
    c = serve(monkeypatch, tmp_path, dev, http=True)
    until, slow, errs = time.monotonic() + 45, [], []

    def trials(r):
        s = hub(c.path)
        while time.monotonic() < until:
            hold = s.hold()
            if r.random() < 0.5:
                time.sleep(r.uniform(0, 2.0))
            elif (why := s.wait_ready()) is not None:
                errs.append(why)
            else:
                n = s.frames
                time.sleep(0.5)
                if s.frames - n < 8 or c.d.profile != "ball":
                    errs.append(f"{s.frames - n} frames in 0.5 s, profile {c.d.profile}, {s.state}, {s.fault}")
            hold.release()
            time.sleep(r.choice([0, 0, r.uniform(0, 1.5)]))
        s.over.set()
        s.close()

    def reads():
        while time.monotonic() < until:
            for p in ("/status", "/detections?wait=0.02", "/snap"):
                dt, code, _ = get(c.url + p)
                if dt > (1.6 if p == "/snap" else 0.6) or code != 200:
                    slow.append((p, round(dt, 2), code))
            time.sleep(0.05)

    def dies(r):
        """Subscribers that ask and are gone at once, or half way through their line."""
        while time.monotonic() < until:
            x = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            x.connect(c.path)
            line = json.dumps({"op": "subscribe", "head": "ball", "spec": {}, "f": 650.0, "center": [640, 480], "stamp_lag": 0.0, "queue": 16}).encode() + b"\n"
            x.sendall(line[: r.choice([10, len(line)])])
            time.sleep(r.choice([0, 0.1, 0.5]))
            x.close()
            time.sleep(r.uniform(0.2, 3))

    ts = [threading.Thread(target=trials, args=(random.Random(r.random()),)) for _ in range(2)]
    ts += [threading.Thread(target=reads), threading.Thread(target=dies, args=(random.Random(r.random()),))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    ok, how = quiet(c, 20.0)
    print(f"STORM seed={seed} openings={dev.all} fast={dev.fast} errs={errs[:5]} n_errs={len(errs)} slow={slow[:5]} n_slow={len(slow)}")
    assert ok, how
    assert dev.most == 1 and c.d.dead is None and not errs and not slow


@pytest.mark.parametrize("dies", ["no 1280x960 camera", "the camera did not take the exposure", "no frame"])
def test_a_camera_that_does_not_come_back_from_a_reopening_ends_camd_and_the_next_one_serves(tmp_path, dies):
    """A real camd process, started again as Terminal's loop does; its first ball opening is in bunches and the next one fails."""
    state = tmp_path / "state"
    (state / "run").mkdir(parents=True)
    script = tmp_path / "daemon.py"
    script.write_text(
        "import sys, os, time\n"
        "from types import SimpleNamespace\n"
        "import tests.test_beat_life as T\n"
        "from vision import camd, uvc\n"
        "from vision.source import CameraError\n"
        "first = not os.path.exists(sys.argv[1]); open(sys.argv[1], 'w').close(); why = sys.argv[2]; sys.argv = ['camd', '--port', sys.argv[3], '--ball-exposure-ms', '4']\n"
        "n = [0]\n"
        "def fails(*_):\n"
        "    n[0] += 1\n"
        "    if first and n[0] == 2: raise uvc.UvcError(why)\n"
        "    return {}\n"
        "uvc.sys = SimpleNamespace(platform='darwin'); uvc.apply = fails if 'exposure' in why else (lambda *_: {})\n"
        "dev = T.Device((0.3, 0.3), [True] if first else [], {3: CameraError(why)} if first and '1280' in why else {})\n"
        "if first and why == 'no frame':\n"
        "    real = dev.__call__\n"
        "    def opener(e, fps):\n"
        "        s = real(e, fps)\n"
        "        if dev.all == 3:\n"
        "            def read(want=None): time.sleep(1.0); raise CameraError('30 frames in a row not delivered')\n"
        "            s.read = read\n"
        "        return s\n"
        "else: opener = dev\n"
        "camd.open_camera_quiet = opener\n"
        "camd.main()\n"
    )
    port = socket.socket()
    port.bind(("127.0.0.1", 0))
    p = port.getsockname()[1]
    port.close()
    env = {**os.environ, "SP2_STATE_DIR": str(state), "PYTHONPATH": os.getcwd()}
    sock = state / "run" / "camd.sock"

    def start():
        log = open(tmp_path / "log", "ab")
        got = subprocess.Popen([sys.executable, str(script), str(tmp_path / "first"), dies, str(p)], env=env, stdout=log, stderr=log)
        assert holds_within(lambda: sock.exists() and socket.socket(socket.AF_UNIX).connect_ex(str(sock)) == 0, 40.0), (tmp_path / "log").read_text()[-2000:]
        return got

    one = start()
    try:
        s = hub(str(sock))
        hold = s.hold()
        t0 = time.monotonic()
        why = s.wait_ready()
        took = time.monotonic() - t0
        rc = one.wait(10)
        log = (tmp_path / "log").read_text()
        print(f"DIES {dies}: after {took:.2f} s why={why!r} rc={rc} fatal={[json.loads(x)['msg'] for x in log.splitlines() if 'fatal' in x and x.startswith('{')]}")
        assert why is not None and rc == camd.EXIT_DEAD and dies.split(" ")[0] in log
        hold.release()
        hold = s.hold()  # while camd is away
        t0 = time.monotonic()
        gone = s.wait_ready()
        print(f"AWAY after {time.monotonic() - t0:.2f} s why={gone!r}")
        assert gone is not None and time.monotonic() - t0 < 1.0
        hold.release()
        one = start()
        hold = s.hold()
        assert s.wait_ready() is None
        assert holds_within(lambda: s.frames > 60, 5.0)
        hold.release()
        s.over.set()
        s.close()
    finally:
        one.kill()


def test_no_thread_of_the_seconds_log_outlives_its_subscriber(monkeypatch, tmp_path, caplog):
    from vision import camd_seconds

    monkeypatch.setattr(camd_seconds, "EVERY_S", 0.05)
    caplog.set_level(logging.INFO, "vision.camd")
    c = serve(monkeypatch, tmp_path, Device((0.05, 0.05)))
    names = lambda: [t.name for t in threading.enumerate()].count("ball-seconds")  # noqa: E731
    keep = hub(c.path)
    hold = keep.hold()
    assert keep.wait_ready() is None and holds_within(lambda: names() == 1)
    real, k = camd_uds.send, [0]

    def send(conn, msg):
        if msg.get("op") == "ok":
            k[0] += 1
            if k[0] % 2:
                raise BrokenPipeError
        real(conn, msg)

    monkeypatch.setattr(camd_uds, "send", send)
    line = {"op": "subscribe", "head": "ball", "spec": {}, "f": 650.0, "center": [640, 480], "stamp_lag": 0.0, "queue": 16}
    for i in range(24):
        x = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        x.connect(c.path)
        x.sendall(json.dumps(line | ({"f": "none"} if i % 6 == 5 else {})).encode() + b"\n")
        x.settimeout(3)
        if i % 3:
            x.recv(100)
        x.close()
    assert holds_within(lambda: names() == 1 and c.srv.subs == 1, 5.0), (names(), c.srv.subs)
    hold.release()
    keep.over.set()
    keep.close()
    assert holds_within(lambda: names() == 0 and c.srv.subs == 0, 5.0), (names(), c.srv.subs)


def test_the_wait_the_reopenings_have():
    print("WAIT", SUBSCRIBE_S, realsensor.READY_S, uvc.REOPENS, uvc.LOOK_S)
    assert CameraError and Target


def test_who_comes_as_the_last_one_leaves_gets_the_ball_stream(monkeypatch, tmp_path):
    """The leaver has found itself the last one and is about to switch the camera back when the next one subscribes."""
    c = serve(monkeypatch, tmp_path, Device(QUIET))
    a, b = hub(c.path), hub(c.path)
    first = a.hold()
    assert a.wait_ready() is None
    real, leaving = c.d.set_profile, threading.Event()

    def switch(name):
        if name == "board" and not leaving.is_set():
            leaving.set()
            time.sleep(0.6)
        return real(name)

    monkeypatch.setattr(c.d, "set_profile", switch)
    first.release()
    assert leaving.wait(5)
    second = b.hold()
    assert b.wait_ready() is None
    time.sleep(1.5)
    assert c.d.profile == "ball" and b.sensor.info["fps"] == 120.0
    second.release()
    for x in (a, b):
        x.over.set()
        x.close()
    ok, how = quiet(c)
    assert ok, how


@pytest.mark.parametrize("ask", ["/profile?name=board", "/record?name=c&mode=plate&seconds=1"])
def test_nothing_asked_of_camd_opens_a_second_camera_or_records_a_camera_that_is_away(monkeypatch, tmp_path, ask):
    c = serve(monkeypatch, tmp_path, Device(QUIET, [True] * (uvc.REOPENS + 1)), http=True)
    s = hub(c.path)
    hold = s.hold()
    assert holds_within(lambda: c.d.profile == "ball")
    time.sleep(0.3)
    openings = c.dev.fast
    code = get(c.url + ask, method="POST")[1]
    assert code in (200, 201) and openings == 1 and c.dev.fast == uvc.REOPENS + 1  # (answered when the opening was over)
    assert c.dev.most == 1
    s.wait_ready()
    hold.release()
    s.over.set()
    s.close()
    get(c.url + "/stop", method="POST")
    ok, how = quiet(c)
    assert ok and c.dev.most == 1, how
