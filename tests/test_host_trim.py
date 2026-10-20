"""host/host.py trim: off it is the host as it was; on, it ramps per the mode's opt-in; host/retlearn.py's contact
bookkeeping for the level (the flight's first contact, the plan and trim of the contact, κ before its update)."""

from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from host.host import Hold, Host
from host.level import RAMP, Level
from host.machine import Status
from host.retlearn import Learner
from host.returnbits import _pose


class Trims(Hold):
    trims = True

    def __init__(self, pose=None, may=True):
        super().__init__(np.zeros(6) if pose is None else np.asarray(pose, float))
        self.may = may

    def may_trim(self) -> bool:
        return self.may


def run(host: Host, n: int, mode) -> list:
    host.mode = mode
    sent = []
    for _ in range(n):
        q = host.q if not sent else sent[-1]
        sent.append(host.tick(host.t + 1 / host.rate, Status(np.full(len(q), host.t), np.array(q))).copy())
    return sent


def test_off_it_sends_what_a_plain_host_sends(rig_json):
    a, b = Host(rig_json), Host(rig_json)
    b.level = Level(b.ik)
    b.level.mean = np.array([1.0, -0.5])  # an estimate, but the mode does not opt in: nothing moves
    pose = np.array([3, -2, 30, 4, -3, 5], float)
    assert np.array_equal(np.array(run(a, 5, Hold(pose))), np.array(run(b, 5, Hold(pose))))
    assert b.trim is None


def test_a_mode_that_opts_in_ramps_toward_the_estimate_and_back_after(rig_json):
    h = Host(rig_json)
    h.level = Level(h.ik)
    h.level.mean = np.array([1.0, -0.5])
    want = h.level.trim()
    run(h, 3, Trims(may=False))
    assert h.trim is None  # not allowed yet
    run(h, 10, Trims())
    assert h.trim is not None and np.abs(h.trim).max() == pytest.approx(min(10 * RAMP / h.rate, np.abs(want).max()))
    run(h, 2000, Trims())
    assert h.trim == pytest.approx(want)
    run(h, 2000, Hold(np.zeros(6)))  # another mode: back to the encoders' own zeros
    assert h.trim is None


class Stub(Learner):  # pyright: ignore[reportIncompatibleVariableOverride] — stand-ins for Return's parts
    def __init__(self, level, paths):
        self.frames, self.contacts, self.past = deque(), [], deque()
        self.level, self.paths, self.strike, self.z_b, self.ball = level, paths, None, 0.0, None  # pyright: ignore[reportAttributeAccessIssue] — stand-ins
        self.spec = SimpleNamespace(level=True)  # pyright: ignore[reportAttributeAccessIssue] — stand-ins
        self.flight = SimpleNamespace(bounces=0, resets=0, measure=lambda px, d, R: (np.zeros(3), np.eye(3)))  # pyright: ignore[reportAttributeAccessIssue] — stand-ins
        self.kappa = SimpleNamespace(new_throw=lambda: None, law=lambda: "after",  # pyright: ignore[reportAttributeAccessIssue] — stand-ins
                                     observe=lambda *a: {"t": 0.5, "v_in": 0, "v_out": 0}, sd=0.02)
        self.planner = SimpleNamespace(law="before", sig=None)  # pyright: ignore[reportAttributeAccessIssue] — stand-ins
        self.b_flight, self.b_seen = None, 0


class Path:
    def __init__(self, v):
        self.v = v

    def at(self, t, d=0):
        return 0.0 if d else self.v


def test_a_bounce_counted_between_frames_is_a_contact(rig_json):
    """An external camera's views move the filter between frames: its bounce is still the frame's contact."""
    seen = []
    lv = SimpleNamespace(observe=lambda m, pose, u, law, ball, trim: seen.append(pose), new_throw=lambda: None)
    s = Stub(lv, (Path(1.0), Path(2.0), Path(5.0)))
    host = SimpleNamespace(trim=None, level=lv)
    s._learn(SimpleNamespace(t=0.4, px=np.zeros(2), d_px=10.0), np.eye(3), False, host)
    s.flight.bounces = 1  # counted by a view, not by this frame
    s._learn(SimpleNamespace(t=0.5, px=np.zeros(2), d_px=10.0), np.eye(3), False, host)
    s._contacts(np.inf)
    assert len(seen) == 1


def test_the_learner_feeds_the_first_contact_with_its_own_plan_and_trim(rig_json):
    seen = []
    lv = SimpleNamespace(observe=lambda m, pose, u, law, ball, trim: seen.append((pose, law, trim)), new_throw=lambda: None)
    s = Stub(lv, (Path(1.0), Path(2.0), Path(5.0)))
    host = SimpleNamespace(trim=np.full(6, 0.01), cal=None, level=lv)
    f = SimpleNamespace(t=0.5, px=np.zeros(2), d_px=10.0)
    s.flight.bounces = 1  # contact 1 of the flight
    s._learn(f, np.eye(3), False, host)
    s.paths, host.trim = (Path(9.0), Path(9.0), Path(9.0)), None  # the plan and trim change before it is measured
    s.flight.bounces = 2  # contact 2: spun, not used
    s._learn(SimpleNamespace(t=0.55, px=np.zeros(2), d_px=10.0), np.eye(3), False, host)
    s._contacts(np.inf)
    assert len(seen) == 1
    pose, law, trim = seen[0]
    assert pose == pytest.approx(_pose(0.0, 1.0, 2.0, 5.0)) and law == "before" and trim == pytest.approx(np.full(6, 0.01))


def test_a_calibrated_zero_error_is_the_trim_at_rest_and_the_levels_sits_on_it(rig_json):
    """Host.cal (ident/): the trim the host keeps whatever the mode; the level estimate adds to it."""
    h = Host(rig_json)
    h.cal = np.full(6, 0.01)
    run(h, 3, Hold(np.zeros(6)))  # a mode that does not opt in: toward cal, not toward 0
    assert h.trim is not None and h.trim.max() > 0
    run(h, 2000, Hold(np.zeros(6)))
    assert h.trim == pytest.approx(h.cal)
    h.level = Level(h.ik)
    h.level.mean = np.array([0.5, 0.0])
    run(h, 2000, Trims())
    assert h.trim == pytest.approx(h.cal + h.level.trim())
    h.cal = None
    run(h, 4000, Hold(np.zeros(6)))
    assert h.trim is None
