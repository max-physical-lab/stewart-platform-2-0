"""host/safety/admission.py: the one judgement of a motion request, served and in-process alike. A script refused on the served
machine (host/safety/certify.py Walks.script_check) is refused in-process (`in_process`, host/simulate.py), and one slowed there is
slowed by the same k, to the same path in k times the time. A planned path over the crank's room is refused by `move`."""

import numpy as np
import pytest

from host.excite import home as stream_home
from host.rate import HOST_HZ
from host.refused import Refused
from host.safety import admission, certify, accel
from host.safety.guard import Safety
from host.safety.admission import in_process
from host.served import realscripts
from host.scriptgen import speed
from core.rig import rig_of


@pytest.fixture(scope="module")
def safety():
    return Safety()


@pytest.fixture(scope="module")
def home():
    return np.asarray(stream_home(), float)


class _Call:
    """What a worker call hears (host/worker.py): never cancelled, progress unread."""

    def cancelled(self) -> bool:
        return False

    def progress(self, stage: str, fraction: float) -> None:
        pass


def _served(safety, name: str, params: dict, home) -> dict:
    """The served check itself: the certify worker's Walks.script_check, on this motion space (its __init__ builds a worker's own)."""
    w = certify.Walks.__new__(certify.Walks)
    w.safety = safety
    return w.script_check(_Call(), name, params, home, HOST_HZ)


def _script(amp, hz, secs=3, mix=1, ramp=1):
    return realscripts.build("wave", realscripts.params("wave", {"amp": amp, "hz": hz, "secs": secs, "mix": mix, "ramp": ramp}))


def test_a_script_refused_on_served_is_refused_in_process(safety, home):
    params = {"amp": [0, 0, 0, 60, 0, 0], "hz": 0.5, "secs": 3, "mix": 1, "ramp": 1}  # 60 deg roll: out of the crank reach
    got = _served(safety, "wave", params, home)
    assert got["bad"] is not None
    with pytest.raises(Refused, match="leaves the motion space"):
        in_process(safety.mover, _script(params["amp"], 0.5), home, HOST_HZ)


def test_a_script_slowed_on_served_is_slowed_identically_in_process(safety, home):
    params = {"amp": [0, 0, 15, 8, 0, 0], "hz": 4, "secs": 3, "mix": 1, "ramp": 1}  # acceleration binds (test_scriptgen)
    got = _served(safety, "wave", params, home)
    assert got["bad"] is None and got["k"] > 1 and got["accel"] > accel.A_PLAN
    script = _script(params["amp"], 4)
    ran = in_process(safety.mover, script, home, HOST_HZ)
    assert ran.duration == pytest.approx(script.duration * got["k"], rel=1e-12)  # the same path, the same k
    np.testing.assert_allclose(ran.trajectory(1.0), script.trajectory(1.0 / got["k"]))
    assert speed(ran, home, HOST_HZ, None)["k"] == pytest.approx(1.0, abs=0.02)  # the slowed script is within the cap


class _Move:
    """A min-jerk move of `T` s from `a` to `b` (host/plan.py's profile): the poses a plan commands, read by accel.ticks."""

    def __init__(self, a, b, T: float):
        self.a, self.b, self.T = np.asarray(a, float), np.asarray(b, float), T

    def __call__(self, t: float) -> np.ndarray:
        u = min(max(t / self.T, 0.0), 1.0)
        return self.a + (self.b - self.a) * (10 * u**3 - 15 * u**4 + 6 * u**5)


def test_a_path_within_the_room_passes_and_one_over_it_is_refused(home):
    rig = rig_of()
    target = home + np.array([0, 0, 0, 10, 0, 0])
    with pytest.raises(ValueError, match="crank acceleration"):
        admission.move(rig, _Move(home, target, 0.02), HOST_HZ)  # 10 deg in 20 ms: far over the crank's room
    admission.move(rig, _Move(home, target, 2.0), HOST_HZ)  # the same turn in 2 s: within it
