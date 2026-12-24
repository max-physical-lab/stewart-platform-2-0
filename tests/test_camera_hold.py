"""#550: the host subscribes to camd's ball head only while a ball run needs it. camd's first subscriber switches the camera to the 120 fps ball
profile (about 0.77 core on felix even at rest); a subscription held by the session from its open to its close kept it there for good.
RemoteSensor(lazy=True) holds no connection until `acquire`, opens it on a thread of its own, and closes it with the last `release`; RealSensor
turns that into a `Hold` the trial takes (host/served/realmodes.py start, released at host/served/realhold.py locked) and into the states
idle / opening / live the readiness reads. A subscription that breaks is dead for whoever holds it, and gone with the last hold: the next look or
run opens a new one (#1970). The camd here is a fake socket (no camera)."""

from __future__ import annotations

import json
import math
import os
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realsensor
from host.served.realsensor import Hold, RealSensor
from host.served.reallive import WATCH_HZ
from host.served.rtrun import SYNC_HZ
from host.session.host import Hold as HoldMode
from host.session.modes import LOST
from tests.livestub import host_stub, real_live, runner_stub, session_stub
from vision import remote
from vision.camd_uds import HB_S
from vision.detect import DetectorSpec
from vision.remote import RemoteSensor

OPEN_S = 0.4  # s: this camd's answer to a subscription (the real one reopens the camera first)
WAIT_S = 5.0


class Camd:
    """A camd's ball head: any number of subscribers, each answered (after `delay`) and then sent a frame every 10 ms until it leaves (`mute`: its
    socket is closed instead, before a frame). `first`: what the first one is answered instead. `silent`: from this subscriber on (0: the first)
    they are answered and sent nothing more."""

    def __init__(self, delay: float = 0.0, mute: bool = False, first: dict | None = None, silent: float = math.inf):
        self.mute, self.first, self.silent = mute, first, silent
        self.path = os.path.join(tempfile.mkdtemp(), "camd.sock")
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(8)
        self.delay, self.opened, self.left, self.lock = delay, 0, 0, threading.Lock()
        self.conns: list[socket.socket] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn: socket.socket) -> None:
        with conn:
            conn.makefile("rb").readline()  # the subscription
            with self.lock:
                nth, self.opened = self.opened, self.opened + 1
                self.conns.append(conn)
                answer, self.first = self.first, None
            time.sleep(self.delay)
            try:
                ok = {"op": "ok", "info": {"size": [1280, 960]}, "clock": "monotonic"}
                conn.sendall(json.dumps(answer or ok).encode() + b"\n")
                if answer is not None:
                    return
                if nth >= self.silent:
                    conn.recv(1)  # (until it leaves)
                k = 0
                while not self.mute and nth < self.silent:
                    now = time.monotonic()
                    line = {
                        "k": k,
                        "t": now,
                        "ready": now,
                        "px": [100.0, 50.0],
                        "d_px": 20.0,
                        "conf": 0.9,
                        "mode": "track",
                        "drop_q": 0,
                        "drop_drv": 0,
                    }
                    conn.sendall((json.dumps(line) + "\n").encode())
                    k += 1
                    time.sleep(0.01)
            except OSError:
                pass
        with self.lock:
            self.left += 1

    def drop(self) -> None:
        """Every subscriber's socket closed, as a camd that exits (and is started again) leaves them; the next one is answered."""
        with self.lock:
            conns, self.conns = self.conns, []
        for conn in conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # (that subscriber left already)

    def quit(self) -> None:
        """camd is gone, its socket file too: every subscriber's socket is closed, and there is nothing to connect to."""
        os.unlink(self.path)
        self.drop()


def until(pred, timeout: float = WAIT_S) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.005)
    return bool(pred())


def ticked(rs: RealSensor) -> bool:
    """The host's tick takes the frames in (RealSensor.poll), then reads the state."""
    rs.poll()
    return rs.state == "live"


def lazy(camd: Camd | str) -> RemoteSensor:
    path = camd if isinstance(camd, str) else camd.path
    return RemoteSensor(path, DetectorSpec(), 650.0, 1280, 960, lazy=True, queue_max=64)


def test_a_lazy_sensor_holds_no_subscription_at_rest():
    camd = Camd()
    s = lazy(camd)
    time.sleep(0.1)
    assert camd.opened == 0 and s.phase == "idle" and s.update() == []
    assert s.report()["phase"] == "idle"
    s.stop()


def test_acquire_opens_it_and_release_closes_it_and_again():
    camd = Camd()
    s = lazy(camd)
    s.acquire()
    assert until(lambda: s.phase == "live") and camd.opened == 1
    assert until(lambda: len(s.update()) > 0), "frames flow while held"
    assert set(s.report()["open_s"]) == {"ok_s", "first_frame_s"}, (
        "the open is timed (camd's answer, the first frame): the profile switch's measure"
    )
    s.release()
    assert s.phase == "idle" and until(lambda: camd.left == 1), (
        "camd sees the subscriber leave (it takes the camera back to the board rate)"
    )
    assert s.update() == [] and s.error is None, "a release is not a fault"
    s.acquire()
    assert until(lambda: s.phase == "live") and camd.opened == 2
    assert until(lambda: len(s.update()) > 0)
    s.stop()


def test_camd_sees_a_subscriber_leave_at_once_with_nothing_on_the_line():
    """Its reader is blocked in a read then: the camera would stay at the ball rate until that one gives up."""
    camd = Camd(silent=0)
    s = lazy(camd)
    s.dead_after = 10 * WAIT_S
    s.acquire()
    assert until(lambda: s.sock is not None)
    s.release()
    assert until(lambda: camd.left == 1)
    s.stop()


def test_the_subscription_lasts_until_the_last_holder_lets_go():
    camd = Camd()
    s = lazy(camd)
    s.acquire()
    s.acquire()
    assert until(lambda: s.phase == "live")
    s.release()
    time.sleep(0.1)
    assert s.phase == "live" and camd.left == 0 and camd.opened == 1
    s.release()
    assert s.phase == "idle" and until(lambda: camd.left == 1)
    s.stop()


def test_acquire_does_not_wait_for_camd():
    """The host's tick takes the same locks: the subscription's answer (seconds, the camera reopening) is waited for on a thread of its own."""
    camd = Camd(delay=OPEN_S)
    s = lazy(camd)
    t0 = time.monotonic()
    s.acquire()
    assert time.monotonic() - t0 < OPEN_S / 2
    assert s.phase == "opening"
    assert until(lambda: s.phase == "live", OPEN_S + WAIT_S)
    s.stop()


def test_a_release_while_it_opens_leaves_nothing_open():
    camd = Camd(delay=OPEN_S)
    s = lazy(camd)
    s.acquire()
    s.release()
    assert until(lambda: camd.opened == 1)
    assert until(lambda: camd.left == 1, OPEN_S + WAIT_S) and s.phase == "idle" and s.sock is None
    s.stop()


class Then:
    """`lock`, with `act` run once, right after the thread `who` has let it go: another holder that comes between two steps of that thread."""

    def __init__(self, lock, who: str, act):
        self.lock, self.who, self.act = lock, who, act

    def __enter__(self) -> None:
        self.lock.acquire()

    def __exit__(self, *exc) -> None:
        self.lock.release()
        if self.act is not None and threading.current_thread().name == self.who:
            act, self.act = self.act, None
            act()


def served(s: RemoteSensor) -> bool:
    """The holder has a camera, and it goes on sending."""
    return until(lambda: s.phase == "live") and until(lambda: len(s.update()) > 0) and s.error is s.open_error is None


def test_a_holder_that_comes_as_the_last_one_lets_go_gets_a_camera():
    camd = Camd()
    s = lazy(camd)
    s.acquire()
    assert until(lambda: s.phase == "live")
    s.lock = cast(Any, Then(s.lock, threading.current_thread().name, s.acquire))
    s.release()
    assert served(s) and s.wants == 1 and camd.opened == 2, (s.phase, s.wants, camd.opened)
    s.stop()


@pytest.mark.parametrize("first", [None, {"op": "error", "why": "busy"}, {"op": "ok"}])
def test_a_holder_that_comes_as_an_open_gives_up_gets_a_camera(first):
    """Given up as nobody wants it any more (`first` None), refused, or answered with what cannot be read."""
    camd = Camd(delay=OPEN_S, first=first)
    s = lazy(camd)
    came = threading.Event()
    s.lock = cast(Any, Then(s.lock, "remote-open", lambda: (s.acquire(), came.set())))
    s.acquire()
    if first is None:
        assert until(lambda: camd.opened == 1)
        s.release()
    assert came.wait(WAIT_S) and served(s) and camd.opened == 2, (s.phase, s.open_error, camd.opened)
    s.stop()


def test_an_open_that_fails_says_why_and_is_no_fault():
    s = lazy(os.path.join(tempfile.mkdtemp(), "no-camd.sock"))
    s.acquire()
    assert until(lambda: s.open_error is not None) and s.phase == "idle"
    assert s.update() == [] and s.error is None
    s.release()
    s.stop()


def test_a_stopped_sensor_is_not_opened_again():
    camd = Camd()
    s = lazy(camd)
    s.stop()
    with pytest.raises(RuntimeError, match="closed"):
        s.acquire()
    assert camd.opened == 0


def test_a_camd_that_goes_while_held_is_the_cameras_fault():
    """What a held camera always was: the run's own camera dying is the host's to stop on (RealSensor.fault), not a quiet idle."""
    camd = Camd()
    s = lazy(camd)
    s.acquire()
    assert until(lambda: s.phase == "live")
    assert s.sock is not None
    s.sock.shutdown(socket.SHUT_RDWR)  # (the line breaks under the reader)
    assert until(lambda: s.error is not None)
    with pytest.raises(RuntimeError, match="camera stopped"):
        s.update()
    s.stop()


class Balancing:
    """A mode that drives on the camera's frames, keeping them."""

    label = "balance"

    def __init__(self):
        self.seen = 0

    def frame(self, f, host) -> None:
        self.seen += 1


def tick(rs: RealSensor, mode: Any) -> tuple[Any, list, Any]:
    """(the runner, its log's rows, one pass of its camera poll): the tick's part of the camera (realsensor.poll_sensor) over a host in `mode`."""
    rows: list = []
    host = host_stub(mode=mode, setpoint=None)
    host.frame = lambda f: host.mode.frame and host.mode.frame(f, host)
    runner = runner_stub(host=host, sensor=rs, log=SimpleNamespace(add=lambda kind, **k: rows.append((kind, k))))
    return runner, rows, lambda: realsensor.poll_sensor(runner, rs)


def test_a_run_that_lost_its_camera_never_sees_it_again_and_the_next_look_opens_a_new_one():
    """#1970, REAL 12-25: camd sent nothing for 0.5 s in a ball trial. The trial ended, and every look and Balance after it was refused until the
    hub was started again, with camd up all along."""
    camd, balance = Camd(), Balancing()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    runner, rows, look = tick(rs, balance)
    run = rs.hold()
    assert until(lambda: look() or balance.seen > 3)
    camd.drop()  # (camd itself is up: it answers the next subscriber)
    assert until(lambda: look() or runner.host.mode is not balance), "the mode that drove on the frames is stopped"
    why = "camd closed the socket"
    assert isinstance(runner.host.mode, HoldMode) and rows == [("camera_fault", {"why": why})]
    seen, end = balance.seen, time.monotonic() + 0.2
    runner.host.mode = (
        balance  # (a mode put in while the run still holds the broken view gets nothing from it and is stopped too)
    )
    while time.monotonic() < end:
        look()
    assert isinstance(runner.host.mode, HoldMode) and len(rows) == 2 and balance.seen == seen
    assert rs.state == "dead" and rs.report()["fault"] == why
    reader = rs.hold(run=False)  # (a look meanwhile is told why, at once, and opens nothing beside the run)
    assert rs.wait_ready() == why
    reader.release()
    assert rs.state == "dead" and camd.opened == 1

    run.release()
    look()
    assert rs.state == "idle" and rs.fault is None and rs.report()["fault"] is None and camd.opened == 1
    for opened, by_run in ((2, False), (3, True)):  # the next look, then the next run
        hold, runner.host.mode, balance.seen = rs.hold(by_run), balance, 0
        assert until(lambda: look() or balance.seen > 0) and rs.wait_ready() is None and rs.fault is None
        hold.release()
        assert camd.opened == opened and rs.state == "idle"
    assert len(rows) == 2
    rs.close()


def test_a_kept_look_lets_go_of_a_camera_that_broke_under_a_run():
    """A reader's hold outlives its look by LINGER_S: on a broken subscription it would keep the next run and the next look off a new one."""
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    _, _, look = tick(rs, HoldMode())
    rs.linger(rs.hold(run=False))
    run = rs.hold()
    assert until(lambda: ticked(rs))
    camd.drop()
    assert until(lambda: rs.state == "dead") and rs.poll() == []
    look()
    run.release()
    assert rs.state == "idle"
    again = rs.hold()
    assert until(lambda: ticked(rs)) and camd.opened == 2
    again.release()
    rs.close()


def test_the_loss_stops_the_mode_with_a_second_run_waiting_for_the_camera():
    camd, balance = Camd(), Balancing()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    runner, _, look = tick(rs, balance)
    run, following = rs.hold(), rs.hold()
    assert until(lambda: look() or balance.seen > 3)
    camd.drop()
    assert until(lambda: rs.fault is not None)
    look()
    assert isinstance(runner.host.mode, HoldMode)
    run.release()
    following.release()
    rs.close()


def test_a_broken_subscription_leaves_the_next_one_no_frame_and_no_spot():
    """The next one has a new detector behind it, and has sent nothing yet: it is opening, not live on what the last one left."""
    camd = Camd(silent=1)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    run = rs.hold()
    assert rs.sensor.wait(3)
    rs.still = object()
    camd.drop()
    assert until(lambda: rs.fault is not None)
    run.release()
    assert rs.sensor.update() == []
    again = rs.hold()
    assert until(lambda: rs.sensor.sock is not None) and camd.opened == 2
    assert rs.state == "opening" and rs.still is None
    again.release()
    rs.close()


def test_a_camera_that_breaks_before_its_first_frame_is_dead_not_opening():
    camd = Camd(silent=0)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    run = rs.hold()
    assert until(lambda: rs.sensor.sock is not None) and rs.state == "opening"
    camd.drop()
    assert until(lambda: rs.fault is not None) and rs.state == "dead"
    run.release()
    assert rs.state == "idle"
    rs.close()


def test_a_closed_session_keeps_no_look_and_no_subscription():
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    rs.linger(rs.hold(run=False))
    assert rs.sensor.wait(1)
    timer = rs.lingering[0]
    rs.close()
    assert rs.lingering is None and timer.finished.is_set() and rs.sensor.wants == 0
    assert until(lambda: camd.left == 1)


@pytest.mark.parametrize("run", [True, False])
def test_a_camera_that_stops_while_no_mode_drives_on_it_is_in_the_log_once(run):
    """A certification's camera, or a look's (its hold outlives it, and the tick lets go of it): the log has the reason, once for each loss."""
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    _, rows, look = tick(rs, HoldMode())
    row = ("camera_fault", {"why": "camd closed the socket"})
    for _ in range(2):
        hold = rs.hold(run)
        if not run:
            rs.linger(hold)
        assert until(lambda: look() or rs.state == "live" and rs.told is None) and not rows
        camd.drop()
        assert until(lambda: look() or rows)
        look()
        assert rows == [row] and rs.state == ("dead" if run else "idle")
        rows.clear()
        hold.release()
    rs.close()


def test_a_camd_that_goes_before_a_frame_time_after_time_is_in_the_log_once_and_each_asker_is_told():
    """One that is started again in a loop would fill the log otherwise: the next row comes after a frame."""
    camd = Camd(mute=True)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    _, rows, look = tick(rs, HoldMode())
    for _ in range(3):
        hold = rs.hold()
        assert until(lambda: look() or rs.fault is not None)
        look()
        assert rs.wait_ready() == "camd closed the socket"
        hold.release()
    assert camd.opened == 3 and rows == [("camera_fault", {"why": "camd closed the socket"})]
    rs.close()


@pytest.mark.parametrize("run", [True, False])
def test_a_camera_that_is_gone_says_why_at_each_try(run):
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    hold = rs.hold(run)
    assert until(lambda: ticked(rs))
    camd.quit()
    assert until(lambda: rs.fault is not None)
    assert rs.wait_ready() == "camd closed the socket"
    hold.release()
    for _ in range(2):
        assert rs.state == "idle" and rs.fault is None
        hold = rs.hold(run)
        assert "FileNotFoundError" in str(rs.wait_ready())
        hold.release()
    rs.close()


@pytest.mark.parametrize("run", [True, False])
def test_a_camera_that_breaks_before_its_first_frame_says_why_at_once(run):
    """camd answers and is gone: the one who waits is told that, not that no frame came within READY_S."""
    camd = Camd(mute=True)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    done = threading.Event()
    ticking = threading.Thread(target=lambda: [rs.poll() or time.sleep(0.001) for _ in iter(done.is_set, True)])
    ticking.start()
    hold, t0 = rs.hold(run), time.monotonic()
    try:
        assert rs.wait_ready() == "camd closed the socket"
        assert time.monotonic() - t0 < realsensor.READY_S / 2
    finally:
        done.set()
        ticking.join()
    hold.release()
    assert rs.state == "idle" and camd.opened == 1
    rs.close()


def test_a_camera_that_is_always_open_is_held_for_nothing():
    class Always:
        def update(self):
            return []

        def stop(self):
            pass

    rs = RealSensor(Always(), cast(Any, None), time.monotonic)
    hold = rs.hold()
    assert isinstance(hold, Hold) and hold.sensor is None and rs.state == "live" and rs.wait_ready(WAIT_S) is None
    hold.release()


def test_the_readiness_sees_idle_opening_and_live():
    camd = Camd(delay=OPEN_S)
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    assert rs.state == "idle"
    hold = rs.hold()
    assert rs.state == "opening"
    assert until(lambda: rs.sensor.phase == "live", OPEN_S + WAIT_S)
    assert until(lambda: ticked(rs)), "live once the tick has taken a frame in"
    assert rs.wait_ready() is None
    hold.release()
    assert rs.state == "idle"
    rs.close()


def test_a_hold_is_released_once_however_many_ends_say_so():
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    one, two = rs.hold(), rs.hold()
    assert until(lambda: rs.sensor.phase == "live")
    one.release()
    one.release()
    assert rs.sensor.phase == "live", "the other holder's camera stays open"
    two.release()
    assert rs.state == "idle"
    rs.close()


def test_wait_ready_says_why_it_is_not():
    rs = RealSensor(lazy(os.path.join(tempfile.mkdtemp(), "no-camd.sock")), cast(Any, None), time.monotonic)
    hold = rs.hold()
    assert "FileNotFoundError" in str(rs.wait_ready()), (
        "an open that failed: its reason, at once, not after the timeout"
    )
    hold.release()
    camd = Camd(delay=OPEN_S)
    rs2 = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    hold = rs2.hold()
    assert "no frame within" in str(rs2.wait_ready(OPEN_S / 4))
    hold.release()
    rs.close()
    rs2.close()


def test_the_ready_wait_covers_camds_answer_and_a_first_frame():
    assert realsensor.READY_S >= remote.SUBSCRIBE_S + remote.DEAD_AFTER_S


def test_a_silent_camera_ends_its_trial_within_the_life_of_the_filters_estimate():
    """The law steers on the estimate alone from camd's last line on: the client's timeout, a pass of the tick that reads it and one of the watchdog that
    ends the trial. One heartbeat lost is not a dead camd."""
    assert remote.DEAD_AFTER_S + 1 / SYNC_HZ + 1 / WATCH_HZ <= LOST + 0.1
    assert 2 * HB_S < remote.DEAD_AFTER_S


def test_a_hold_that_ends_the_trial_releases_the_camera(monkeypatch):
    """host/served/realhold.py locked: the trial's end (a Stop, the watchdog's `over`) takes the camera's hold with it, once."""
    from host.served import realmodes, reallive

    monkeypatch.setattr(realmodes, "finish_trial", lambda *a: None)
    freed: list[int] = []
    live: Any = real_live(None, lambda m: None)
    live.session = session_stub(
        host=SimpleNamespace(ticks=(), mode=None, setpoint=None, t=1.0, trim=None),
        runner=SimpleNamespace(lock=threading.RLock(), since=lambda mark: {"overruns": 0, "ticks": 1}, mark=lambda: 0),
        mode="trial",
    )
    live.spec = SimpleNamespace(kind="real")
    live.trials.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
    live.trials.mark, live.trials.sig = 0, "sig"
    live.trials.camera = Hold(SimpleNamespace(release=lambda: freed.append(1)))
    reallive.RealLive.hold(cast(Any, live), why="stopped by the page")
    assert freed == [1] and live.trials.camera is None
    reallive.RealLive.hold(cast(Any, live), why="again")
    assert freed == [1], "a second hold has no camera to release"


@pytest.mark.parametrize("over", [False, True])
def test_a_trial_that_lost_its_camera_ends_there_and_the_next_one_gets_a_new_camera(monkeypatch, over):
    """The tick stops the Balance at the loss; the watchdog then ends its trial as at a guard trip, not at its last second: held on, the broken view
    kept every look and Balance out until then. Lost with its time up (`over`: it put the ball down), it ends the same way, and once."""
    from host.served import realhold, realmodes

    ends: list[str] = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, *a: ends.append(ended))
    camd, balance = Camd(), Balancing()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    runner, rows, look = tick(rs, balance)
    live: Any = real_live(None, lambda m: None)
    live.session = session_stub(host=runner.host, runner=runner, log=runner.log)
    live.spec = SimpleNamespace(kind="real")
    runner.host.power = "on"
    live.trials.trial = SimpleNamespace(over=lambda t: over, stage="s", mode="balance", record=None)
    live.trials.mark, live.trials.sig, live.trials.camera = runner.mark(), "sig", rs.hold()
    assert until(lambda: look() or balance.seen > 3)
    camd.drop()
    assert until(lambda: look() or runner.host.mode is not balance)
    realhold.watch(live)
    realhold.watch(live)
    why = "camd closed the socket"
    said = [("camera_fault", {"why": why}), ("watchdog_hold", {"why": f"the camera stopped: {why}"})]
    assert until(lambda: bool(ends)) and ends == [f"the camera stopped: {why}"] and rows == said
    assert live.trials.trial is None and isinstance(runner.host.mode, HoldMode) and rs.state == "idle"
    seen, following = balance.seen, rs.hold()
    assert until(lambda: ticked(rs)) and camd.opened == 2 and balance.seen == seen
    following.release()
    rs.close()


@pytest.mark.parametrize(
    "but, ends",
    [
        ({}, True),
        ({"trial": None}, False),  # (a camera that broke under a look)
        (
            {"over": True},
            True,
        ),  # its time was up and the ball not put down yet: the plate stands where the camera left it
        ({"camera": None}, False),  # a machine without one
        ({"fault": None}, False),  # held for something else
        ({"mode": Balancing()}, False),  # the tick has not stopped it yet: it does, and says so, first
    ],
)
def test_only_a_trial_stopped_for_its_lost_camera_ends_for_it(but, ends):
    from host.served.realhold import camera_lost

    has = {"trial": 1, "over": False, "camera": 1, "fault": "gone", "mode": HoldMode(), **but}
    live: Any = real_live(None, lambda m: None)
    live.trials.trial = has["trial"] and SimpleNamespace(over=lambda t: has["over"])
    camera = has["camera"] and SimpleNamespace(fault=has["fault"])
    s = session_stub(host=host_stub(mode=has["mode"], t=1.0), runner=runner_stub(sensor=camera))
    assert camera_lost(live, s) == ("the camera stopped: gone" if ends else None)
