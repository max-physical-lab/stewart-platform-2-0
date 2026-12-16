"""host/served/realwall.py: the served machine's wall is the simulation's Safety, polled by a companion thread. Certified poses reach the host's Stream
mode in order and only while that mode is the host's; ranges go to the page that asked; a refused start or a failed walk ends the stream where
the host is (Hold) and every page hears it in the simulation's words. A fake Safety stands in for the wall's child (no coal here)."""

import threading
from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from host.session.host import Hold
from host.served.realwall import RealWall
from host.safety.guard import wire_of
from tests.livestub import session_stub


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


def _tick(w):
    w._follow()
    got = []
    while (p := w.safety.poll()) is not None:
        got.append(p)
    replies = w.safety.drain()
    for p in got:
        w._hand(p)
    for m in replies:
        w._reply(m)


def test_certified_poses_reach_the_stream_in_order_and_a_target_goes_to_the_wall():
    sf = FakeSafety()
    live, out = _live(sf)
    w, mode = RealWall(live), Mode()
    live.session.host.mode = mode
    w.anchor(mode, np.zeros(6))
    w.stream([1, 0, 0, 0, 0, 0])
    assert [list(x) for x in sf.sent] == [
        [1, 0, 0, 0, 0, 0]
    ] and mode.got == []  # nothing followed before the wall answers
    sf.chain.extend([np.array([0.5, 0, 0, 0, 0, 0]), np.array([1.0, 0, 0, 0, 0, 0])])
    _tick(w)
    assert mode.got == [[0.5, 0, 0, 0, 0, 0], [1.0, 0, 0, 0, 0, 0]]


def test_a_start_outside_the_wall_is_refused_as_the_simulation_refuses_it():
    sf = FakeSafety()
    live, _ = _live(sf)
    w = RealWall(live)
    with pytest.raises(ValueError, match="outside the motion space"):
        w.anchor(Mode(), np.array([0, 0, -200.0, 0, 0, 0]))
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
    _tick(w)
    assert out == [{"type": "ranges", "to": 7, "lo": [0] * 6, "hi": [1] * 6}]


def test_a_failed_walk_ends_the_stream_where_the_host_is_and_every_page_hears_it():
    sf = FakeSafety()
    live, out = _live(sf)
    w, mode = RealWall(live), Mode()
    live.session.host.mode = mode
    w.anchor(mode, np.zeros(6))
    sf.anchored = False  # Safety.poll left the stream (its walk failed)
    sf.replies.append(("error", "stream", "ValueError: boom", 1, 3))
    _tick(w)
    assert isinstance(live.session.host.mode, Hold) and w.mode is None
    assert out == [{"type": "error", "message": "the wall (stream): ValueError: boom"}]


def test_a_pose_after_the_host_left_the_stream_is_dropped():
    sf = FakeSafety()
    live, _ = _live(sf)
    w, mode = RealWall(live), Mode()
    live.session.host.mode = mode
    w.anchor(mode, np.zeros(6))
    live.session.host.mode = Hold(np.zeros(6))  # a Stop
    sf.chain.append(np.ones(6))
    _tick(w)
    assert mode.got == [] and w.mode is None and not sf.anchored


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
