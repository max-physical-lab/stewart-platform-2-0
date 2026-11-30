"""A camera fault on the real link, end to end on the emulator (P5.2): the session opened with the emulator's own camera (its frames
written to a pipe the host's tick reads, host/emucam.py), the camera's read failing, and the platform held where it stands by the tick
(host/served/realrun.py `_look`), with the session alive: the tick loop runs, the link answers, Balance is refused until the session is opened
again. The emulator loads the simulator (lane n = 2)."""

import os
from types import SimpleNamespace

import numpy as np
import pytest

from host import machsel
from host.served import realmodes
from host.host import Hold
from host.served.realsession import Session
from tests.realws import on_again

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))
SETTLE = 0.5  # link s of frames before the fault is injected


@pytest.fixture(scope="module")
def cam():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu={"booted": True, "seed": 3}, camera="emu")
    yield s
    s.close()


def _until(s, pred, timeout=20.0):
    end = s.clock.now() + timeout
    while not pred():
        if s.clock.now() > end:
            return False
        s.clock.sleep(0.02)
    return True


def _pose(s):
    with s.runner.lock:
        return s.host.measured().copy()


def test_frames_arrive_on_the_tick_from_the_emulators_camera(cam):
    assert _until(cam, lambda: cam.runner.sensor is not None and cam.runner.sensor.report()["frames"] > 0), cam.report()
    rep = cam.report()["camera"]
    assert rep["source"] == "emu" and rep["state"] == "live" and rep["fault"] is None


def _unplug(s) -> None:
    """The camera's read fails from now on, and the tick has seen it: each test that needs the fault makes it (xdist's `load` spreads a
    module's tests over workers, each with its own session, so no test may lean on another having run first)."""
    def unplugged():
        raise OSError("camera unplugged")

    s.runner.sensor.sensor.update = unplugged
    assert _until(s, lambda: s.runner.sensor_fault is not None), "no fault reached the tick"


def test_a_failing_camera_holds_the_platform_and_the_session_lives(cam):
    cam.clock.sleep(SETTLE)
    _unplug(cam)
    with cam.runner.lock:
        assert isinstance(cam.host.mode, Hold)
    rep = cam.report()
    assert rep["camera_fault"] == "OSError: camera unplugged" and rep["mode"] == "hold" and rep["failed"] is None
    a = _pose(cam)
    cam.clock.sleep(0.5)
    assert np.abs(_pose(cam) - a).max() < 0.5  # held where it stood (mm, deg)


def test_balance_is_refused_while_the_camera_is_down(cam):
    """Balance is a trial (host/served/realmodes.py start): the readiness gate refuses it with the camera dead (host/safety/modegate.py), and so would
    the start's own check (runner.sensor_fault)."""
    _unplug(cam)
    if cam.status().state != "on":
        on_again(cam)  # (braked at connect: on, so the refusal is the camera's, not power's)
    live = SimpleNamespace(spec=machsel.parse("emu"), session=cam, rig_kind="platform")
    with pytest.raises(ValueError, match="camera"):
        realmodes.start(live, None, {"type": "mode", "mode": "balance", "secs": 1.0})
    assert cam.status().state in ("off", "on", "stopped") and cam.report()["failed"] is None  # the link answers: the session is alive (braked at connect: stopped)
