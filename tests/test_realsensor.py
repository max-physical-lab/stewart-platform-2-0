"""host/served/realsensor.py RealSensor (the camera on the real machine's tick) and the runner's reaction to a camera fault (host/served/realrun.py
`_look`): a failing read is the camera's fault, kept and not retried, and a mode that takes frames is put in Hold; a host bug in a frame
is still the host's death. Pure: a fake sensor on a fake clock, a stub host and machine (no simulator, no assets)."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.session.host import Hold
from host.base.clock import Clock as LinkClock
from host.served.realrun import RealRunner
from host.served.realsensor import STALE_S, RealSensor, open_sensor
from host.base.linkvocab import Status
from tests.manualclock import ManualClock
from tests.machinestub import MachineStub

NO_CAM: Any = None  # (the camera model is not what these test)


class Fake:
    """A sensor whose update() returns the frames it is given, or raises what it is given."""

    def __init__(self, frames=(), raises=None):
        self.frames, self.raises, self.calls, self.stopped = list(frames), raises, 0, False

    def update(self):
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        out, self.frames = self.frames, []
        return out

    def stop(self):
        self.stopped = True

    def report(self):
        return {"source": "fake"}


def test_frames_pass_and_the_last_frame_time_is_kept():
    clk, f = ManualClock(), Fake(frames=["a", "b"])
    s = RealSensor(f, NO_CAM, clk)
    clk.t = 1.0
    assert s.poll() == ["a", "b"] and s.frames == 2 and s.last == 1.0
    clk.t = 1.1
    assert s.poll() == [] and s.age(clk.t) == pytest.approx(0.1)
    assert s.state == "live"


def test_no_frame_for_stale_s_is_stale_and_a_frame_makes_it_live_again():
    clk, f = ManualClock(), Fake()
    s = RealSensor(f, NO_CAM, clk)
    clk.t = STALE_S + 0.01
    assert s.state == "stale"
    f.frames = ["x"]
    s.poll()
    assert s.state == "live"


def test_a_read_that_raises_is_the_fault_kept_and_not_read_again():
    f = Fake(raises=OSError("camera unplugged"))
    s = RealSensor(f, NO_CAM, ManualClock())
    assert s.poll() == [] and s.state == "dead"
    assert s.fault == "OSError: camera unplugged"
    f.raises = None
    f.frames = ["late"]
    assert s.poll() == [] and f.calls == 1 and s.fault == "OSError: camera unplugged"


def test_report_is_the_sensors_with_the_state_and_fault():
    clk = ManualClock()
    s = RealSensor(Fake(), NO_CAM, clk)
    r = s.report()
    assert (
        r["source"] == "fake" and r["state"] == "live" and r["fault"] is None and r["frames"] == 0
    )  # (since the open)
    clk.t = 2.0
    assert s.report()["state"] == "stale" and s.report()["age_s"] == 2.0
    s.close()


def test_open_sensor_none_is_no_camera_and_emu_needs_its_pipe():
    assert open_sensor("none", {}, ManualClock()) is None
    with pytest.raises(ValueError, match="pipe"):
        open_sensor("emu", {}, ManualClock())


class StubHost:
    """What the runner touches: a mode, a setpoint, the frames it takes, and a tick that answers its setpoint."""

    def __init__(self, mode):
        self.mode, self.setpoint, self.frames = mode, np.array([0.0, 0.0, 10.0, 0.0, 0.0, 0.0]), []
        self.ticks = ()  # (no command history: a stop holds, host/session/brake.py stop_mode)

    def belief(self, t):
        return np.eye(3), np.zeros(3)

    def tick(self, t, status):
        return np.zeros(6)

    def frame(self, f):
        if f == "host-bug":
            raise ValueError("a mode's bug")
        self.frames.append(f)


class StubMachine(MachineStub):
    def __init__(self):
        super().__init__()
        self.sent = []

    def status(self):
        return Status(np.zeros(6), np.zeros(6), state="off")

    @property
    def msg(self):  # (the G474's own latest STATUS: ServedMachine.msg)
        return SimpleNamespace(status=self.status())

    def send(self, q, t=None):
        self.sent.append(t)


class FrameMode:
    """A mode that takes frames (Balance and the camera modes do)."""

    label = "balance"

    def frame(self, f, host):
        pass


def runner(host, sensor):
    machine: Any = StubMachine()  # (the calls the tick makes; not a served machine)
    return RealRunner(host, machine, LinkClock(), sensor=sensor)


def test_frames_reach_the_host_before_its_tick():
    host = StubHost(FrameMode())
    r = runner(host, RealSensor(Fake(frames=["f1", "f2"]), NO_CAM, ManualClock()))
    r.tick(0.0)
    assert host.frames == ["f1", "f2"] and r.sensor_fault is None


def test_a_camera_fault_holds_a_frame_mode_keeps_the_loop_and_is_kept():
    host = StubHost(FrameMode())
    r = runner(host, RealSensor(Fake(raises=OSError("gone")), NO_CAM, ManualClock()))
    r.tick(0.0)  # no exception: the camera's fault is not the host's death
    assert isinstance(host.mode, Hold) and np.array_equal(host.mode.target, host.setpoint)
    assert r.sensor_fault == "OSError: gone" and r.failed is None
    r.tick(0.001)  # and the loop goes on, with the platform held
    machine: Any = r.machine
    assert len(machine.sent) == 2 and isinstance(host.mode, Hold)


class NoFrames:
    frame = None  # a mode that takes no frames (as Hold and ScriptRun declare it)


def test_a_mode_without_frames_is_not_changed_but_the_fault_is_recorded():
    host = StubHost(NoFrames())
    mode = host.mode
    r = runner(host, RealSensor(Fake(raises=OSError("gone")), NO_CAM, ManualClock()))
    r.tick(0.0)
    assert host.mode is mode and r.sensor_fault == "OSError: gone"


def test_a_host_bug_in_a_frame_is_still_the_host_death():
    host = StubHost(FrameMode())
    r = runner(host, RealSensor(Fake(frames=["host-bug"]), NO_CAM, ManualClock()))
    with pytest.raises(ValueError, match="mode's bug"):
        r.tick(0.0)


@pytest.mark.parametrize(
    "waited, worked, cause",
    [
        (0.0, 0.1, "wake"),
        (1.2, 0.2, "lock"),
        (0.1, 1.3, "work"),
        (0.9, 0.2, "wake"),  # (1.1 s of a 1.25 period: not an overrun of its own; a period of 1.0 would call it "lock")
        (0.7, 0.7, "lock"),  # (the tie: waiting for the lock is named first)
        (0.6, 0.65, "work"),
    ],
)
def test_an_overrun_is_put_down_to_what_held_the_tick_before_it(waited, worked, cause):
    """#606: a period of 1.25 (the unit is the period's)."""
    assert RealRunner.late_cause(waited, worked, 1.25) == cause


def test_the_runs_loop_numbers_carry_the_causes():
    r = runner(StubHost(FrameMode()), None)
    mark = r.mark()
    r.late_by["lock"] += 2
    assert r.since(mark)["late_by"] == {"lock": 2, "work": 0, "wake": 0}


class LookSensor:
    """A sensor with one frame a tick that keeps what the runner shows it: the frames, and the plate it may ask."""

    fault = None

    def __init__(self):
        self.shown = []

    def poll(self):
        return ["f1"]

    def look(self, frames, plate):
        self.shown.append((frames, plate))


def test_the_runner_shows_the_sensor_each_ticks_frames_and_the_measured_plate():
    """#630, #638, #666: the room's spots are judged against where the encoders say the plate is (vision/still.py)."""
    host, sensor = StubHost(FrameMode()), LookSensor()
    at = np.array([1.0, 2.0, 3.0, 0.0, 0.0, 0.0])
    cast(Any, host).__dict__.update(
        t=0.0, center=np.array([0.0, 0.0, 10.0]), reads=lambda t, base: (at - np.asarray(base), np.zeros(6))
    )
    runner(host, sensor).tick(0.0)
    ((frames, plate),) = sensor.shown
    R, x = plate()
    assert frames == ["f1"] and host.frames == ["f1"] and np.allclose(R, np.eye(3)) and np.allclose(x, [1.0, 2.0, 13.0])


def test_a_crank_rig_with_no_setpoint_shows_the_sensor_no_frames_to_judge():
    """The crank rig's Engine has no pose: `_look` must not hand the sensor a plate to ask (host.setpoint is None there)."""
    host, sensor = StubHost(FrameMode()), LookSensor()
    cast(Any, host).setpoint = None
    runner(host, sensor).tick(0.0)
    assert sensor.shown == [] and host.frames == ["f1"]


class SpotSensor:
    """A sensor that can be told a spot of the room, keeping the ones it was told."""

    def __init__(self):
        self.told = []

    def spot(self, px, d_px):
        self.told.append((px, d_px))

    def stop(self):
        pass


def test_an_outline_with_no_diameter_is_no_spot_to_tell():
    """A proven-still outline whose frame has no diameter (`d_px` None) is not told to the sensor: a spot is a px and a diameter."""
    s = RealSensor(SpotSensor(), NO_CAM, ManualClock())
    cast(Any, s).still = SimpleNamespace(
        look=lambda t, px, R, x: np.array([5.0, 6.0])
    )  # (everything is proven still: the diameter decides)

    frames = [SimpleNamespace(t=0.0, px=(1.0, 1.0), d_px=None), SimpleNamespace(t=0.1, px=(1.0, 1.0), d_px=12.0)]
    s.look(cast(Any, frames), lambda: (np.eye(3), np.zeros(3)))
    assert [d for _, d in s.sensor.told] == [12.0]
