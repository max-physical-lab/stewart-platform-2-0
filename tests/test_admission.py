"""host/safety/admission.py: the one judgement of a motion request, served and in-process alike. A script the served path refuses
(host/served/realscripts.py certified, through the certify worker's Walks) is refused in-process (`in_process`, host/session/simulate.py), and one it
slows is slowed by the same k, to the same path in k times the time. A planned path over the crank's room is refused by `move`.
The served side is pinned by what it answers (its refusal's time, its k), not by the judge it calls."""

from collections import OrderedDict

import numpy as np
import pytest

from host.rules.excite import home as stream_home
from host.base.rate import HOST_HZ
from host.base.refused import Refused
from host.safety import accel, admission
from host.safety.admission import in_process
from host.safety.guard import Safety
from host.served import certjobs, realscripts, routinerun
from host.rules.scriptmath import speed
from core.rig import rig_of

from tests.helpers import routine_cmd


@pytest.fixture(scope="module")
def safety():
    return Safety()


@pytest.fixture(scope="module")
def home():
    return np.asarray(stream_home(), float)


class _Call:
    """What a worker call hears (host/base/worker.py): never cancelled, progress unread."""

    def cancelled(self) -> bool:
        return False

    def progress(self, stage: str, fraction: float | None) -> None:
        pass


class _Done:
    """A finished worker call: its answer is there at once."""

    def __init__(self, value):
        self.value = value

    def result(self, timeout=None):
        return self.value

    def answer(self, timeout=None):
        return self.value


class _Walks:
    """The served path's worker handle (host/served/realscripts.py `_ask` calls `call`): the certify worker's `script_check` run here,
    in this process, on this motion space."""

    def __init__(self, safety):
        self.w = certjobs.Walks.__new__(certjobs.Walks)
        self.w.safety = safety
        self.w.judged = OrderedDict()  # (the walk memory __init__ makes: #419)

    def call(self, name, *args, progress=None):
        return _Done(getattr(self.w, name)(_Call(), *args))


def _loaded(params: dict) -> routinerun.Loaded:
    """The saved wave routine of `params` (compiled and saved into this test's routines folder), as the command that runs it loads it."""
    return routinerun.resolve(routine_cmd("wave", params, amp=1.0))


def _served(safety, loaded: routinerun.Loaded, home):
    """What the served path answers for a routine: realscripts.certified -> (the planner, the check) or its Refused."""
    return realscripts.certified(_Walks(safety), loaded, home, HOST_HZ, rig_of())


def _refused_time(err: str) -> str:
    return err.split("leaves the motion space at ")[1].split(" s")[0]


# Measured on this checkout (2026-12-01): the wave's 60 deg roll leaves the motion space at 1.19 s.
REFUSED = {"amp": [0, 0, 0, 60, 0, 0], "hz": 0.5, "secs": 3, "mix": 1, "ramp": 1}
# Measured on this checkout (2026-12-01): the wave's acceleration binds, k = sqrt(7766 / A_PLAN) = 1.2535, the same as in-process.
SLOWED = {"amp": [0, 0, 15, 8, 0, 0], "hz": 4, "secs": 3, "mix": 1, "ramp": 1}


def test_a_script_refused_on_served_is_refused_in_process_at_the_same_time(safety, home):
    loaded = _loaded(REFUSED)
    with pytest.raises(Refused, match="leaves the motion space") as served:
        _served(safety, loaded, home)
    assert _refused_time(str(served.value)) == "1.19"
    with pytest.raises(Refused, match="leaves the motion space") as local:
        in_process(safety.mover, loaded.script(), home, HOST_HZ)
    assert _refused_time(str(local.value)) == "1.19"


def test_a_script_slowed_on_served_is_slowed_identically_in_process(safety, home):
    loaded = _loaded(SLOWED)
    _, got = _served(safety, loaded, home)
    assert got["bad"] is None and got["k"] == pytest.approx(
        1.2535, abs=3e-3
    )  # (the routine is the analytic path sampled at its table spacing: 1.2520 measured 2026-12-07)
    assert got["accel"] > accel.A_PLAN and got["peak"] < got["cap"]  # acceleration binds, not the speed cap
    script = loaded.script()
    ran, k = in_process(safety.mover, script, home, HOST_HZ)
    assert k == got["k"]  # the same k, from the same judge
    assert ran.duration == pytest.approx(script.duration * got["k"], rel=1e-12)  # the same path, in k times the time
    np.testing.assert_allclose(ran.trajectory(1.0), script.trajectory(1.0 / got["k"]))
    assert speed(ran, home, HOST_HZ, None)["k"] == pytest.approx(1.0, abs=0.02)  # the slowed script is within the cap


class _Move:
    """A min-jerk move of `T` s from `a` to `b` (host/rules/plan.py's profile): the poses a plan commands, read by accel.ticks."""

    def __init__(self, a, b, T: float):
        self.a, self.b, self.T = np.asarray(a, float), np.asarray(b, float), T

    def __call__(self, t: float) -> np.ndarray:
        u = min(max(t / self.T, 0.0), 1.0)
        return self.a + (self.b - self.a) * (10 * u**3 - 15 * u**4 + 6 * u**5)


def test_a_path_within_the_room_passes_and_one_over_it_is_refused(home):
    # The served way home (host/session/homeplan.py home_plan) runs plan_path, which needs the delivery asset refreshed
    # (`host.session.delivery` says it is stale in this checkout), so the cases here are hand-built plans of the same profile.
    rig = rig_of()
    target = home + np.array([0, 0, 0, 10, 0, 0])
    with pytest.raises(ValueError, match="crank acceleration"):
        admission.move(rig, _Move(home, target, 0.02), HOST_HZ)  # 10 deg in 20 ms: far over the crank's room
    admission.move(rig, _Move(home, target, 2.0), HOST_HZ)  # the same turn in 2 s: within it
