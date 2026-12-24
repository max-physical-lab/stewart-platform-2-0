"""host/served/realsensor.py RealSensor (the camera on the real machine's tick) and the runner's reaction to a camera fault (host/served/rtrun.py
`_look`): a failing read is the camera's fault, kept and not retried, and a mode that takes frames is put in Hold; a host bug in a frame
is still the host's death. Pure: a fake sensor on a fake clock, a stub host and machine (no simulator, no assets)."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.clock import Clock as LinkClock
from host.served.rtrun import RtRunner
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
    s.hold().release()  # (nothing opens such a camera again: a run's end does not make it whole)
    assert s.state == "dead" and s.poll() == [] and f.calls == 1 and s.fault == "OSError: camera unplugged"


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
        return np.eye(3), np.zeros(3), 0.0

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
    return RtRunner(host, machine, LinkClock(), sensor=sensor)


def test_the_runs_loop_numbers_carry_the_causes():
    r = runner(StubHost(FrameMode()), None)
    mark = r.mark()
    r.late_by["lock"] += 2
    assert r.since(mark)["late_by"] == {"lock": 2, "work": 0, "wake": 0}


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
