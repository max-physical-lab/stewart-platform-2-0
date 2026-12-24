"""host/served/realwall.py: the served machine's wall is the simulation's Safety, polled by a companion thread. Certified poses reach the host's Stream
mode in order and only while that mode is the host's; ranges go to the page that asked; a refused start or a failed walk ends the stream where
the host is (Hold) and every page hears it in the simulation's words. A fake Safety stands in for the wall's child (no coal here)."""

import threading
from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from host.rules import streambudget
from host.rules.setpoint import StreamFilter
from host.rules.streamparts import CrankBudget
from host.session import streamverb
from host.session.host import Hold
from host.session.streammode import Stream
from host.served.realwall import RealWall
from host.safety.guard import wire_of
from tests.livestub import live_stub, resting_machine, session_stub


class FakeSafety:
    def __init__(self):
        self.anchored, self.limit, self.walking = False, None, False
        self.chain, self.replies, self.sent, self.ranged = deque(), [], [], []
        self.wall = SimpleNamespace(stream=self.sent.append, ranges=lambda *a: self.ranged.append(a))

    def start(self, pose):
        if pose[2] < -100:
            raise ValueError("the platform is outside the motion space (x): Move it back in first")
        self.anchored = True

    def leave(self):
        self.anchored, self.limit = False, None

    def send(self, target):
        if not self.anchored:
            raise ValueError("the stream has no start: start it where the host rests")
        self.wall.stream(target)

    def poll(self):
        return self.chain.popleft() if self.chain else None

    def drain(self):  # the real Safety's: the replies in their wire form (host/safety/guard.py wire_of)
        out = [wire_of(m) for m in self.replies]
        self.replies.clear()
        return out


class Mode:
    label = "stream"

    def __init__(self):
        self.got = []

    def set(self, pose):
        self.got.append(np.asarray(pose).tolist())


def _live(safety):
    out = []
    host = SimpleNamespace(ticks=(), mode=None, setpoint=np.zeros(6))
    session = session_stub(host=host, machine=object(), _twin=(None, safety), ready=lambda: (None, safety))
    return SimpleNamespace(session=session, _out=out.append), out


class Between:
    """A lock, with what another thread did just `before` the nth time it is taken, or just `after` it is let go."""

    def __init__(self, act, before=0, after=0):
        self.act, self.before, self.after, self.n = act, before, after, 0

    def __enter__(self):
        self.n += 1
        if self.n == self.before:
            self.act()

    def __exit__(self, *exc):
        if self.n == self.after:
            self.act()


def _streaming(sf):
    """(the wall feeding a stream the host runs, its mode, the host, a new stream's mode, what starts that one, the words to the pages)."""
    live, out = _live(sf)
    w, old, new = RealWall(live), Mode(), Mode()
    host = live.session.host
    host.mode = old
    w.anchor(np.zeros(6))
    w.feed(old, np.ones(6))

    def restart():  # a Stop, then a new stream
        w.anchor(np.zeros(6))
        host.mode = new
        w.feed(new, np.ones(6))

    return w, old, host, new, restart, out


def test_certified_poses_reach_the_stream_in_order_and_a_target_goes_to_the_wall():
    sf = FakeSafety()
    live, out = _live(sf)
    w, mode = RealWall(live), Mode()
    live.session.host.mode = mode
    w.anchor(np.zeros(6))
    w.feed(mode, [1, 0, 0, 0, 0, 0])
    assert [list(x) for x in sf.sent] == [
        [1, 0, 0, 0, 0, 0]
    ] and mode.got == []  # nothing followed before the wall answers
    sf.chain.extend([np.array([0.5, 0, 0, 0, 0, 0]), np.array([1.0, 0, 0, 0, 0, 0])])
    w.turn()
    assert mode.got == [[0.5, 0, 0, 0, 0, 0], [1.0, 0, 0, 0, 0, 0]]


def test_a_start_outside_the_wall_is_refused_as_the_simulation_refuses_it():
    sf = FakeSafety()
    live, _ = _live(sf)
    w = RealWall(live)
    with pytest.raises(ValueError, match="outside the motion space"):
        w.anchor(np.array([0, 0, -200.0, 0, 0, 0]))
    with pytest.raises(ValueError, match="no start"):
        w.feed(Mode(), np.zeros(6))
    assert w.mode is None
    with pytest.raises(ValueError, match="no start"):
        w.stream(np.zeros(6))


def test_ranges_go_to_the_page_that_asked():
    sf = FakeSafety()
    live, out = _live(sf)
    w = RealWall(live)
    w.ranges(7, np.zeros(6), [np.full(6, -1.0), np.full(6, 1.0)])
    assert sf.ranged[0][0] == 7
    sf.replies.append(("ranges", 7, {"lo": [0] * 6, "hi": [1] * 6}))
    w.turn()
    assert out == [{"type": "ranges", "to": 7, "lo": [0] * 6, "hi": [1] * 6}]


def test_a_failed_walk_ends_the_stream_where_the_host_is_and_every_page_hears_it():
    sf = FakeSafety()
    live, out = _live(sf)
    w, mode = RealWall(live), Mode()
    live.session.host.mode = mode
    w.anchor(np.zeros(6))
    w.feed(mode, np.ones(6))
    sf.anchored = False  # Safety.poll left the stream (its walk failed)
    sf.replies.append(("error", "stream", "ValueError: boom", 1, 3))
    w.turn()
    assert isinstance(live.session.host.mode, Hold) and w.mode is None
    assert out == [{"type": "error", "message": "the wall (stream): ValueError: boom"}]


def test_an_error_that_is_not_the_streams_leaves_it_running():
    sf = FakeSafety()
    w, old, host, _, _, out = _streaming(sf)
    sf.replies.append(("error", "ranges", "ValueError: boom", 1, 3))  # (the stream still has its anchor)
    w.turn()
    assert host.mode is old and w.mode is old and sf.anchored
    assert out == [{"type": "error", "message": "the wall (ranges): ValueError: boom"}]


def test_a_pose_after_the_host_left_the_stream_is_dropped():
    sf = FakeSafety()
    live, _ = _live(sf)
    w, mode = RealWall(live), Mode()
    live.session.host.mode = mode
    w.anchor(np.zeros(6))
    w.feed(mode, np.ones(6))
    live.session.host.mode = Hold(np.zeros(6))  # a Stop
    sf.chain.append(np.ones(6))
    w.turn()
    assert mode.got == [] and w.mode is None and not sf.anchored


def _verb(monkeypatch, sf, install):
    """(the wall, the host) after the `stream` verb started one toward z 5 mm; `install(host, mode, wall)` stands in for live.drive."""
    monkeypatch.setattr(
        streambudget, "stream_filter", lambda rig, rate, start: StreamFilter(CrankBudget(30.0, 5000.0), start)
    )
    session = _live(sf)[0].session
    session.machine, session.require_on = resting_machine(), lambda *a, **k: None
    session.ready = lambda: (SimpleNamespace(rig={}), sf)
    live = live_stub(session=session)
    live.wall = w = RealWall(live)
    w.mode = Mode()  # a stream the host has left, which the wall's thread has not looked at yet
    live.drive = lambda page, mode, *a: install(session.host, mode, w)
    streamverb.stream(live, 1, {"type": "stream", "target": [0, 0, 5.0, 0, 0, 0]})
    sf.chain.append(np.array([0, 0, 5.0, 0, 0, 0]))
    w.turn()
    return w, session.host


@pytest.mark.parametrize("look", ["before the install", "after the install"])
def test_a_new_stream_keeps_its_start_and_target_when_the_walls_thread_looks_around_its_install(monkeypatch, look):
    """The wall's thread looks every POLL_S and the install takes about as long: a look before the host has the mode took it for a stream the
    host had left, dropped its start, and the target was refused ("the stream has no start") with the host left in Stream."""
    sf = FakeSafety()

    def install(host, mode, wall):
        if look == "before the install":
            wall.turn()
        host.mode = mode
        if look == "after the install":
            wall.turn()

    w, host = _verb(monkeypatch, sf, install)
    assert [list(x) for x in sf.sent] == [[0, 0, 5.0, 0, 0, 0]]
    assert isinstance(host.mode, Stream) and w.mode is host.mode
    assert host.mode.filter.goal.tolist() == [0, 0, 5.0, 0, 0, 0]


def test_a_stop_between_the_install_and_the_first_feed_wins(monkeypatch):
    sf, stop, installed = FakeSafety(), Hold(np.zeros(6)), []

    def install(host, mode, wall):
        installed.append(mode)
        host.mode = stop

    w, host = _verb(monkeypatch, sf, install)
    assert host.mode is stop and w.mode is None and not sf.anchored
    assert installed[0].filter.goal.tolist() == [0] * 6  # the walk's pose went nowhere


def test_a_look_at_a_stream_the_host_left_does_not_end_the_one_started_since():
    sf = FakeSafety()
    w, _, host, new, restart, _ = _streaming(sf)
    host.mode = Hold(np.zeros(6))  # a Stop
    w.live.session.runner.lock = Between(restart, after=1)  # (the look)
    w.turn()
    assert w.mode is new and sf.anchored


def test_a_stream_started_just_before_the_poll_gets_the_pose_polled_for_it(monkeypatch):
    sf = FakeSafety()
    w, old, _, new, restart, _ = _streaming(sf)

    def begin():
        restart()
        sf.chain.append(np.ones(6))  # its first pose

    monkeypatch.setattr(w, "lock", Between(begin, before=1))  # (the poll)
    w.turn()
    assert new.got == [[1.0] * 6] and old.got == []


def test_a_pose_walked_for_one_stream_never_reaches_the_next():
    """The way from the new stream's start to that pose was never certified."""
    sf = FakeSafety()
    w, old, host, new, restart, _ = _streaming(sf)
    sf.chain.append(np.full(6, 9.0))
    w.live.session.runner.lock = Between(restart, before=2)  # (the look, then the pose handed on)
    w.turn()
    assert old.got == [] and new.got == [] and w.mode is new and host.mode is new


def test_a_pose_and_a_failed_walk_leave_what_the_host_took_up_since():
    """A move between the poll and the hand: neither the pose nor the error touches it."""
    sf = FakeSafety()
    w, old, host, _, _, _ = _streaming(sf)
    move = Mode()
    sf.chain.append(np.full(6, 9.0))
    sf.anchored = False  # Safety.poll left the stream (its walk failed)
    sf.replies.append(("error", "stream", "ValueError: boom", 1, 3))
    w.live.session.runner.lock = Between(lambda: setattr(host, "mode", move), before=2)
    w.turn()
    assert host.mode is move and move.got == [] and old.got == [] and w.mode is None


def test_a_failed_walk_of_one_stream_does_not_end_the_next():
    sf = FakeSafety()
    w, _, host, new, restart, out = _streaming(sf)
    sf.anchored = False  # Safety.poll left the stream (its walk failed)
    sf.replies.append(("error", "stream", "ValueError: boom", 1, 3))
    w.live.session.runner.lock = Between(restart, before=2)  # (the look, then the stream ended)
    w.turn()
    assert host.mode is new and w.mode is new and sf.anchored
    assert out == [{"type": "error", "message": "the wall (stream): ValueError: boom"}]


def test_the_wall_thread_runs_under_the_sessions_guard_and_its_death_ends_the_session():
    """reallive.py: every thread is guarded. A wall whose poll raises used to end its thread silently (the session kept a stale `limit`)."""
    from host.base.threadguard import guarded

    class Raising(FakeSafety):
        def poll(self):
            raise RuntimeError("the wall's safety broke")

    live, _ = _live(Raising())
    died: list[str] = []
    live.end = SimpleNamespace(
        guarded=lambda fn, name: guarded(fn, lambda e: died.append(f"the {name} thread died: {type(e).__name__}: {e}"))
    )
    w = RealWall(live)
    try:
        threading.excepthook, hook = (
            (lambda args: None),
            threading.excepthook,
        )  # (the re-raised traceback is the guard's design: not printed here)
        w.start()
        for t in [t for t in threading.enumerate() if t.name == "real-wall"]:  # (by name: the thread is the wall's own)
            t.join(3.0)
    finally:
        threading.excepthook = hook
        w.stop()
    assert died == ["the wall thread died: RuntimeError: the wall's safety broke"]
