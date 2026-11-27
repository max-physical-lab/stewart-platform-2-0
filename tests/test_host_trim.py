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
from catching.traj import Path  # (no segments: z0 at every t, speed 0)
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


def test_a_trim_that_brings_the_cranks_back_into_reach_is_not_dropped_while_nothing_is_driven(rig_json):
    """Every crank straight up, past the toggle: no pose closes on the raw angles, the calibrated trim brings them inside. The trim's
    ramp crossing the toggle once judged the sent angles against the setpoint (still pose 0) and dropped the trim: the angles jumped
    back, the ramp began again, a sawtooth in every crank. Off, the angles are only held and reported: the trim stays."""
    h = Host(rig_json)
    sign = np.array([-1.0, 1, -1, 1, -1, 1])
    guess, raw = np.zeros(6), None
    for a in np.arange(60.0, 100.0, 0.5):  # by continuation from pose 0: the first angle no pose closes on (the toggle)
        try:
            guess = h.ik.forward(sign * np.radians(a), guess)
        except ValueError:
            raw = sign * np.radians(a)
            break
    assert raw is not None and h._solve(raw)[1] is not None
    h.cal = -sign * np.radians(20.0)  # the zero error: the true angles are 20° inside
    st = Status(np.zeros(6), raw, state="off")
    dropped = []
    for i in range(int(9 * h.rate)):  # 9 s: the ramp (RAMP rad/s) crosses well within it
        h.tick((i + 1) / h.rate, st)
        dropped.append(h.trim_dropped)
    assert h.lost is None and h.trim is not None and h.trim == pytest.approx(h.cal)
    assert dropped[-1] == 0


def test_enabling_never_moves_a_crank_by_the_trim(rig_json):
    """A calibrated zero error larger than the trim's tolerance, the machine off and then enabled: every tick after the Enable sends the
    angles the drives read. Dropping that trim once sent the held pose's angles untrimmed: each crank jumped by its whole trim (9° on
    the real machine, all six at once: the closed chain torn apart)."""
    h = Host(rig_json)
    sign = np.array([-1.0, 1, -1, 1, -1, 1])
    raw = sign * np.radians(45.0)  # reachable, well inside
    h.cal = np.radians(np.array([-9.5, -8.2, 4.1, 8.5, -3.5, 7.6]))  # the size the real calibration had
    for i in range(int(5 * h.rate)):  # off: the trim ramps to the calibration
        h.tick((i + 1) / h.rate, Status(np.zeros(6), raw, state="off"))
    assert h.trim == pytest.approx(h.cal)
    for i in range(int(5 * h.rate), int(6 * h.rate)):  # enabled: the drives read the same angles and are told them
        sent = h.tick((i + 1) / h.rate, Status(np.zeros(6), raw, state="on"))
        assert np.abs(sent - raw).max() < np.radians(0.2)


def test_a_calibration_too_large_to_be_a_zero_error_is_refused_not_applied(rig_json):
    h = Host(rig_json)
    with pytest.raises(ValueError, match="firmware origin"):
        h.set_cal(np.radians([-9.5, -8.2, 4.1, 8.5, -3.5, 7.6]))  # the real calibration of 2026-11-27: Enable moved each leg by it
    assert h.cal is None
    small = np.radians([0.5, -0.4, 0.3, 0.2, -0.5, 0.4])
    h.set_cal(small)
    assert h.cal == pytest.approx(small)
