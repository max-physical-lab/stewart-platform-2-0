"""#1833: a start is certified from the setpoint, and a hold's setpoint goes on moving after the hold is installed; its install then refused it as a
machine that moved. What a start waits for (host/served/realsession.py wait_still) and what counts as standing (host/served/rtrun.py stands):
the runner is the real one, its loop and its daemon played by hand."""

from __future__ import annotations

import copy
import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.analysis import recdrive
from host.base.linkvocab import Status
from host.rtclient.machine import TELEM_STRIDE
from host.safety import certify
from host.served.realsession import ON_SETTLE_S, Session
from host.served.rtrun import RtRunner
from host.session.brake import Brake
from host.session.host import Follow, Hold
from tests.livestub import host_stub, session_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock
from tests.test_motionprobe import telemetry
from tests.test_recdrive import Mover

RATE = 800.0
FRAME = TELEM_STRIDE / RATE  # link s between two telemetry frames
HOME = np.array([0.0, 0.0, 32.5, 0.0, 0.0, 0.0])
AXES = ("x", "y", "z", "roll", "pitch", "yaw")


class Daemon(MachineStub):
    """The runner's machine: on, its daemon connected and taking what it is told, its link clock the host's."""

    state = "on"

    def __init__(self) -> None:
        super().__init__()
        self.client = SimpleNamespace(
            connected=True,
            rpc=lambda *a, **k: None,
            send_pose_target=lambda *a, **k: None,
            set_cal=lambda *a, **k: None,
        )

    def status(self) -> Status:
        return Status(np.zeros(6), np.zeros(6), state=self.state)

    def host_time(self, link_s: float) -> float:
        return link_s

    def theta(self, snap) -> float:
        return 0.0


class Rig:
    """A host in `mode` and its runner, whose loop the test runs: `frame` mirrors a telemetry frame, `tell` gives the daemon the mode."""

    def __init__(self, mode: Any = None) -> None:
        self.clock = ManualClock()
        self.host = host_stub(setpoint=HOME.copy(), mode=mode or Hold(HOME))
        self.runner = RtRunner(self.host, cast(Any, Daemon()), self.clock, rate=RATE)
        self.ticks = 0

    def frame(self, t: float, pose: Any = HOME) -> None:
        self.ticks += TELEM_STRIDE
        snap = copy.replace(telemetry(0.0, False), link_s=t, ticks=self.ticks, pose=tuple(float(x) for x in pose))
        self.runner.on_telemetry(snap)
        self.runner.mirror_host()

    def tell(self) -> None:
        self.runner.forward_mode()

    def rest(self, t: float, n: int = 10) -> float:
        """`n` frames from `t` on at HOME, the daemon told of the mode: the setpoint stands. -> the last frame's time."""
        for i in range(n):
            self.frame(t + i * FRAME)
            self.tell()
        assert self.runner.stands()
        return t + (n - 1) * FRAME


def test_a_setpoint_stands_after_more_than_one_telemetry_interval_under_the_hold():
    rig = Rig()
    assert not rig.runner.stands(), "no frame yet"
    rig.tell()
    seen = []
    for t in (1.0, 1.0 + FRAME, 1.0 + 2 * FRAME):
        rig.frame(t)
        seen.append(rig.runner.stands())
    assert seen == [False, False, True]


def test_two_frames_of_one_moment_are_no_interval():
    """The daemon also sends a frame at each change of its state: frames are not counted, their time is."""
    rig = Rig()
    rig.tell()
    for t in (1.0, 1.0 + FRAME, 1.0 + FRAME + 0.001, 1.0 + FRAME + 0.002):
        rig.frame(t)
        assert not rig.runner.stands()


@pytest.mark.parametrize("label", ["idle", "move"])
def test_a_new_hold_stands_anew_the_rest_before_it_not_counted(label):
    rig = Rig()
    t = rig.rest(1.0)
    rig.host.mode = Hold(HOME, label)
    assert not rig.runner.stands(), "every frame so far is older than this hold"
    rig.tell()
    seen = []
    for i in (1, 2, 3):
        rig.frame(t + i * FRAME)
        seen.append(rig.runner.stands())
    assert seen == [False, False, True]


def test_frames_mirrored_before_the_daemon_was_told_of_the_hold_do_not_count():
    """The loop held up between its mirror and its send (a slow rpc): the frames it takes meanwhile are of the rest before the hold, however long."""
    rig = Rig()
    t = rig.rest(1.0)
    rig.host.mode = Hold(HOME, "move")
    for i in range(1, 6):
        rig.frame(t + i * FRAME)
        assert not rig.runner.stands()
    rig.tell()
    rig.frame(t + 6 * FRAME)  # sampled just before the daemon heard
    assert not rig.runner.stands()


def test_a_brake_given_another_label_in_place_stands_anew():
    """A second stop keeps the Brake and changes its label (host/session/brake.py stop_mode); a label that is not idle starts the runner's tail."""
    rig = Rig(Brake(HOME, np.zeros(6), 0.01, 0.0))
    t = rig.rest(1.0)
    rig.host.mode.label = "move"
    assert not rig.runner.stands()
    rig.tell()
    rig.frame(t + FRAME)
    assert not rig.runner.stands()


@pytest.mark.parametrize("axis", range(6), ids=AXES)
def test_a_setpoint_that_moves_on_any_axis_does_not_stand(axis):
    rig = Rig()
    t = rig.rest(1.0)
    step = np.zeros(6)
    step[axis] = 1e-3
    for i in range(1, 6):
        rig.frame(t + i * FRAME, HOME + i * step)
        assert not rig.runner.stands()


def test_a_creep_is_not_a_stand():
    """Each frame within the install's comparison of the one before, two of them not: the install would refuse it, so it does not stand."""
    step = np.array([0, 0, 2e-4, 0, 0, 0])
    assert np.allclose(HOME + step, HOME) and not np.allclose(HOME + 2 * step, HOME)
    rig = Rig()
    t = rig.rest(1.0)
    for i in range(1, 12):
        rig.frame(t + i * FRAME, HOME + i * step)
        if i > 1:
            assert not rig.runner.stands(), i


@pytest.mark.parametrize("gap", [float("nan"), 0.5], ids=["a frame with no link time", "a link clock that went back"])
def test_time_that_is_not_known_to_have_passed_does_not_count(gap):
    rig = Rig()
    t = rig.rest(1.0)
    rig.frame(gap)
    assert not rig.runner.stands()
    seen, on = [], gap if np.isfinite(gap) else t + FRAME
    for i in (0, 1, 2):
        rig.frame(on + i * FRAME)
        seen.append(rig.runner.stands())
    assert seen == [False, False, True], "and it stands again from there"


def test_what_a_motion_stood_does_not_count_for_the_hold_put_back_after_it():
    rig = Rig()
    t, hold = rig.rest(1.0), rig.host.mode
    rig.host.mode = Follow(lambda t: HOME)
    rig.tell()
    for i in range(1, 6):
        rig.frame(t + i * FRAME)
    rig.host.mode = hold
    assert not rig.runner.stands()


def test_a_mode_that_drives_never_stands():
    rig = Rig(Follow(lambda t: HOME))
    for i in range(5):
        rig.frame(1.0 + i * FRAME)
        rig.tell()
    assert not rig.runner.stands()


class Waiting:
    """A session on `Rig`, its clock's sleep letting link time pass: the loop runs, a frame each FRAME of the setpoint `pose_at(t)`; `then(t)` is
    what else happens meanwhile."""

    def __init__(self, pose_at=lambda t: HOME, mode: Any = None, then=lambda t: None, **fields: Any) -> None:
        self.rig, self.pose_at, self.then, self.at = Rig(mode), pose_at, then, 0.0
        clock = SimpleNamespace(now=lambda: self.at, sleep=self.sleep)
        fields = {"machine": self.rig.runner.machine, "waiting": None, **fields}
        self.session = session_stub(host=self.rig.host, runner=self.rig.runner, clock=clock, **fields)
        self.watch = certify.Watch({"kind": "move", "name": "move"})

    def sleep(self, dt: float) -> None:
        lock, free = self.rig.runner.lock, []

        def loop_takes_it() -> None:
            free.append(lock.acquire(timeout=1.0))
            if free[0]:
                lock.release()

        t = threading.Thread(target=loop_takes_it)
        t.start()
        t.join()
        assert free == [True], "the loop that mirrors the setpoint takes the runner's lock: a wait must not hold it"
        before, self.at = self.at, self.at + dt
        if int(self.at / FRAME + 1e-6) > int(before / FRAME + 1e-6):
            self.rig.frame(self.at, self.pose_at(self.at))
        self.rig.tell()
        self.then(self.at)

    def require_on(self, **k: Any) -> None:
        self.session.require_on(settle=True, still=self.watch, **k)


def test_a_start_waits_until_the_holds_setpoint_stands():
    w = Waiting(lambda t: HOME + [0, 0, 3.0 * max(0.0, 0.3 - t), 0, 0, 0])
    w.require_on()
    assert 0.3 + FRAME < w.at < 0.3 + 5 * FRAME
    assert np.allclose(w.rig.host.setpoint, HOME)


def test_a_start_from_a_setpoint_that_stands_does_not_wait():
    w = Waiting()
    w.rig.rest(0.0)
    w.require_on()
    assert w.at == 0.0


def test_a_mode_that_drives_is_not_waited_for():
    w = Waiting(mode=Follow(lambda t: HOME))
    w.require_on()
    assert w.at == 0.0


def test_a_caller_that_certifies_nothing_does_not_wait():
    w = Waiting(lambda t: HOME + t)
    w.session.require_on(settle=True)
    assert w.at == 0.0


def test_a_setpoint_that_never_rests_is_refused_and_a_recorder_asks_again(monkeypatch):
    w = Waiting(lambda t: HOME + t)
    with pytest.raises(ValueError, match="was not seen at rest") as e:
        w.require_on()
    assert ON_SETTLE_S <= w.at < ON_SETTLE_S + 0.1
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    c = Mover("done", (str(e.value),))
    recdrive.go(c, HOME)
    assert c.moves == 2


def test_what_cancels_the_start_ends_its_wait():
    w = Waiting(lambda t: HOME + t, then=lambda t: w.watch.cancel("superseded by release") if t > 0.1 else None)
    with pytest.raises(ValueError, match="not run: superseded by release"):
        w.require_on()
    assert w.at < 0.15


def test_a_start_cancelled_before_its_wait_is_refused_from_a_setpoint_that_stands_too():
    w = Waiting()
    w.rig.rest(0.0)
    w.watch.cancel()
    with pytest.raises(ValueError, match="a Stop came"):
        w.require_on()


@pytest.mark.parametrize(
    "of, why",
    [
        (lambda w: setattr(w.rig.runner.machine, "state", "off"), "the machine is off"),
        (lambda w: setattr(w.rig.host, "lost", "no pose"), "not while the pose is unknown"),
    ],
    ids=["the machine is not on", "the pose is lost"],
)
def test_a_start_the_machine_refuses_is_refused_before_any_wait(of, why):
    w = Waiting(lambda t: HOME + t)
    of(w)
    with pytest.raises(ValueError, match=why):
        w.require_on()
    assert w.at == 0.0


def test_the_wait_is_the_sessions_own():
    assert Waiting().session.wait_still.__func__ is Session.wait_still, "the double under test keeps the product's wait"
