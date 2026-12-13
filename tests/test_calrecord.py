"""host/calrun/calrecord.py (calrun.record): the RECORDABLE table against ident's steps, the refusals, and the recorders on a
fake session (the can poll and the h5 repeat write what ident's analysers read; a collect hands the tape on and answers later). Pure."""

from concurrent.futures import Future
from types import SimpleNamespace

from pathlib import Path

import numpy as np
import pytest

from host.calrun import calhandlers, calmarks, calrecord
from host.tapes.runlog import RunLog
from host.cal.bringup_steps import H5_REPEATS
from core import paths
from host.cal.calfile import STEPS
from ident.ctx import Ctx
from ident.step_can import analyse_h5, analyse_can


def _unused(*_a):
    raise AssertionError("the served hub is not used by this recording")


@pytest.fixture
def cal(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    return tmp_path / "runs"


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


class FakeMachine:
    has_firmware = False  # (no HEALTH frames: the simulated poll reads the CAN counters from the app only)

    def __init__(self, sess):
        self.sess = sess

    def status(self):
        return SimpleNamespace(t=np.full(6, 1.0), q=self.sess.q, state=self.sess.state, drives=["on"] * 6, fault=None)


class FakeSession:
    """Enough of host/served/realsession.py's Session for the recorders: a pose, drives that release and rest, a clock."""

    def __init__(self, at_home=True):
        self.clock = Clock()
        self.state = "on"
        self.q = np.radians(np.full(6, 16.0))
        self.landed = np.radians(np.full(6, 16.0 - 2.0))
        self.home = np.zeros(6)
        self.pose = np.zeros(6) if at_home else np.full(6, 5.0)
        self.lost = None
        self.machine = FakeMachine(self)
        self.runner = SimpleNamespace(lock=__import__("threading").RLock())
        self.host = SimpleNamespace(lost=None, measured=lambda: self.pose.copy())

    def status(self):
        return self.machine.status()

    def ready(self):
        return (SimpleNamespace(home=self.home),)

    def power_rules(self, action, leg=None):  # (the energizing halves: the rules have no read here)
        pass

    def send_power(self, action, leg=None):
        self.drive_power(action, leg)

    def drive_power(self, action, leg=None):
        if action == "release":
            self.state = "off"
            self.q = self.landed.copy()
        elif action == "enable":
            self.state = "on"

    def wait(self, state, timeout):
        return self.state in (state if isinstance(state, tuple) else (state,))


def live_of(sess):
    # (no Stop count: a command admitted with none checks nothing; the H5 Enable goes through the Stop check, `stops.check`)
    return SimpleNamespace(session=sess, admitted_epoch=lambda: None, stops=SimpleNamespace(check=lambda epoch: None, came_since=lambda epoch: False))


def test_the_table_covers_every_bring_up_step_once():
    assert set(calrecord.RECORDABLE) == set(STEPS)
    assert {s.stage for s in calrecord.RECORDABLE.values()} == {"a", "b", "c", "d"}


def test_every_step_is_recordable_by_a_known_recorder_or_says_why():
    for name, s in calrecord.RECORDABLE.items():
        assert (s.recorder in calrecord.RECORDERS) != (s.recorder is None), name
        if s.recorder is None:
            assert s.why, name
    assert calrecord.RECORDABLE["can"].recorder == "can" and calrecord.RECORDABLE["h5"].recorder == "h5"


def test_a_step_not_yet_recordable_is_refused_with_its_reason(cal):
    with pytest.raises(ValueError, match="not recordable yet: "):
        calrecord.start(live_of(FakeSession()), None, {"step": "validate"})
    with pytest.raises(ValueError, match="step 'nope'"):
        calrecord.start(live_of(FakeSession()), None, {"step": "nope"})


def test_no_platform_session_is_refused(cal):
    with pytest.raises(ValueError, match="rig: no platform session"):
        calrecord.start(SimpleNamespace(session=None), None, {"step": "can"})


def test_can_writes_the_poll_ident_reads(cal):
    out = calrecord.start(live_of(FakeSession()), None, {"step": "can"})
    assert isinstance(out, dict) and out["file"].endswith("can.json")
    o = analyse_can(Ctx(dir=cal.parent, mode="real", cal=None))  # type: ignore[arg-type]  # cal=None: the test's input, no calibration file (Ctx types it CalFile)
    assert [c.ok for c in o.checks if not c.warn] and all(c.ok for c in o.checks if not c.warn)


def test_h5_appends_one_repeat_per_call_and_ident_reads_the_file(cal):
    sess = FakeSession()
    for k in (1, 2):
        out = calrecord.start(live_of(sess), None, {"step": "h5"})
        assert isinstance(out, dict) and out["repeats"] == k and out["of"] == H5_REPEATS
    assert sess.state == "off"  # released after each repeat
    o = analyse_h5(Ctx(dir=cal.parent, mode="real", cal=None))  # type: ignore[arg-type]  # cal=None: the test's input, no calibration file (Ctx types it CalFile)
    assert [c.name for c in o.checks if c.name == "repeats"] and not next(c for c in o.checks if c.name == "repeats").ok  # two of ten


def test_h5_refuses_a_plate_that_is_not_at_home(cal):
    with pytest.raises(ValueError, match="not at home"):
        calrecord.start(live_of(FakeSession(at_home=False)), None, {"step": "h5"})


def test_h5_refuses_an_unknown_pose(cal):
    sess = FakeSession()
    sess.host.lost = "no encoder pose"
    with pytest.raises(ValueError, match="pose is unknown"):
        calrecord.start(live_of(sess), None, {"step": "h5"})


def test_servo_collect_refuses_a_recording_that_is_not_there(cal):
    hub = calrecord.Hub(script=_unused, mode=_unused, tape_path=lambda name: Path(f"/nonexistent/{name}.tape.mcap"), collect=_unused)
    with pytest.raises(ValueError, match="no recording of that name"):
        calrecord.start(live_of(FakeSession()), None, {"step": "servo", "scale": 0.25, "collect": True}, hub)


def test_a_served_recording_without_the_served_hub_is_refused(cal):
    """The served recorders (a script, a trial) need the served machine's hub; without one they refuse before anything starts."""
    with pytest.raises(ValueError, match="no served hub is wired"):
        calrecord.start(live_of(FakeSession()), None, {"step": "servo", "scale": 1.0})


def test_a_step_that_writes_its_files_as_it_records_has_nothing_to_collect(cal):
    with pytest.raises(ValueError, match="there is no tape to collect"):
        calrecord.start(live_of(FakeSession()), None, {"step": "can", "collect": True})


@pytest.fixture
def no_read(monkeypatch):
    """A collect on the hub hands the tape on: it must not read it (#872)."""
    monkeypatch.setattr(calmarks, "collect_holds", _unused)
    monkeypatch.setattr(RunLog, "from_tape", _unused)
    monkeypatch.setattr(RunLog, "read_tape", _unused)


@pytest.mark.parametrize(
    ("msg", "name", "holds"),
    [
        ({"step": "servo"}, "servo", False),
        ({"step": "latency", "k": 2}, "latency_2", False),
        ({"step": "legmap"}, "legmap_probe", True),
        ({"step": "camera"}, "camera_holds", True),
        ({"step": "camera", "part": "still"}, "camera_still", False),
    ],
)
@pytest.mark.usefixtures("no_read")
def test_a_collect_hands_the_tape_to_the_run_files_child(cal, tmp_path, msg, name, holds):
    (tmp_path / f"{name}.tape.mcap").write_bytes(b"x")
    asked, pending = [], Future()
    hub = calrecord.Hub(script=_unused, mode=_unused, tape_path=lambda n: tmp_path / f"{n}.tape.mcap", collect=lambda *a: asked.append(a) or pending)
    assert calrecord.start(live_of(FakeSession()), None, msg | {"collect": True}, hub) is pending
    assert asked == [(str(tmp_path / f"{name}.tape.mcap"), str(cal / f"{name}.npz"), holds)]


def test_a_collect_is_answered_when_the_tape_has_been_read(cal, tmp_path):
    (tmp_path / "servo.tape.mcap").write_bytes(b"x")
    pending = [Future(), Future()]
    queue = iter(pending)
    hub = calrecord.Hub(script=_unused, mode=_unused, tape_path=lambda n: tmp_path / f"{n}.tape.mcap", collect=lambda *a: next(queue))
    sent, refused = [], []
    live = SimpleNamespace(**vars(live_of(FakeSession())), _out=sent.append, tell_refused=lambda page, msg, why: refused.append((page, msg["id"], why)))
    handler = calhandlers.record(hub)
    msg = {"type": "calrun", "action": "record", "step": "servo", "collect": True}
    handler(live, 7, msg | {"id": "a"})
    handler(live, 7, msg | {"id": "b"})
    assert sent == [] and refused == []  # the command thread is free while the tape is read
    pending[0].set_result({"file": "servo.npz"})
    assert sent == [{"type": "calrun", "action": "record", "to": 7, "id": "a", "ok": True, "data": {"file": "servo.npz"}}]
    pending[1].set_exception(ValueError("collect: a torn tape"))
    assert refused == [(7, "b", "collect: a torn tape")] and len(sent) == 1


def test_the_marker_steps_say_what_is_missing_not_that_the_pattern_is_undecided():
    assert calrecord.RECORDABLE["homing"].recorder == "homing" and calrecord.RECORDABLE["legmap"].recorder == "legmap"
    assert calrecord.RECORDABLE["camera"].recorder == "camera" and calrecord.RECORDABLE["latency"].recorder == "latency"
