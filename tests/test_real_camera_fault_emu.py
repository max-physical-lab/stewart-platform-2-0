"""A camera fault on the real link, end to end on the emulator: the session opened with the emulator's own camera (its frames
written to a pipe the host's tick reads, host/emu/emucam.py), the camera's read failing, and the platform held where it stands by the tick
(hwc/serve/machine/runner.py `_loop`), with the session alive: the tick loop runs, the link answers, Balance is refused until the session is opened
again (nothing opens the emulator's camera a second time; camd's opens again: tests/test_camera_lost.py). The emulator loads the simulator (lane n = 2)."""

import numpy as np
import pytest

from host.served import sessionopen
from host.session import machsel
from host.served import realmodes
from hwc.serve.machine.modes import Hold
from tests.waiting import holds_within
from tests.realws import on_again
from tests.emufix import SCALE, powered
from tests.livestub import live_stub

SETTLE = 0.5  # link s of frames before the fault is injected


@pytest.fixture(scope="module")
def cam():
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), camera="emu"
    )
    yield s
    s.close()


def _pose(s):
    with s.runner.lock:
        return s.host.measured().copy()


def test_frames_arrive_on_the_tick_from_the_emulators_camera(cam):
    assert holds_within(
        lambda: cam.runner.sensor is not None and cam.runner.sensor.report()["frames"] > 0,
        clock=cam.clock,
        interval=0.02,
    ), cam.report()
    rep = cam.report()["camera"]
    assert rep["source"] == "emu" and rep["state"] == "live" and rep["fault"] is None


def _unplug(s) -> None:
    """The camera's read fails from now on, and the tick has seen it: each test that needs the fault makes it (xdist's `load` spreads a
    module's tests over workers, each with its own session, so no test may lean on another having run first)."""

    def unplugged():
        raise OSError("camera unplugged")

    s.runner.sensor.sensor.update = unplugged
    assert holds_within(lambda: s.runner.sensor.fault is not None, clock=s.clock, interval=0.02), (
        "no fault reached the tick"
    )


def test_a_failing_camera_holds_the_platform_and_the_session_lives(cam):
    cam.clock.sleep(SETTLE)
    _unplug(cam)
    with cam.runner.lock:
        assert isinstance(cam.host.mode, Hold)
    rep = cam.report()
    assert rep["camera"]["fault"] == "OSError: camera unplugged" and rep["mode"] == "idle" and rep["failed"] is None
    a = _pose(cam)
    cam.clock.sleep(0.5)
    assert np.abs(_pose(cam) - a).max() < 0.5  # held where it stood (mm, deg)


def test_balance_is_refused_while_the_camera_is_down(cam):
    """Balance is a trial (host/served/realmodes.py start): the readiness gate refuses it with the camera dead, and says why (host/session/modegate.py)."""
    _unplug(cam)
    if cam.status().state != "on":
        on_again(cam)  # (braked at connect: on, so the refusal is the camera's, not power's)
    live = live_stub(spec=machsel.parse("emu"), session=cam)
    with pytest.raises(ValueError, match="camera is dead: OSError: camera unplugged"):
        realmodes.start(live, None, {"type": "mode", "mode": "balance", "secs": 1.0})
    assert (
        cam.status().state in ("off", "on", "stopped") and cam.report()["failed"] is None
    )  # the link answers: the session is alive (braked at connect: stopped)
