"""The live session's batching (host/session/runner.py advance: the plant takes a run of steps in one kernel call) is
bit-identical to stepping one step at a time (plant batches False). One seed, the same moves and a rest: the
plant's state bit for bit (qpos, qvel, act, the warm start), each drive's state, the C firmware's status and
the host's setpoint, at every segment's end."""

import numpy as np
import pytest

from core.profile import along
from host.session.delivery import STEADY, _Stepwise
from host.emu.cmachine import CMachine
from host.session.host import Host
from hwc.serve.machine.modes import Follow
from hwc.motor.emu.clocks import machine_clocks
from host.session.runner import Runner
from plant.plant import Plant

pytestmark = pytest.mark.slow  # runs the machine (the plant): npm test only, like the repo's other plant tests

RATE, REST, MOVE_S = 800, 2.0, 1.0  # s: a min-jerk move, slow enough not to meet the drives' ceiling
SEED = 4
FROM, TO = np.zeros(6), np.array([15, -10, 12, 8, -5, 10.0])


def _session(stepwise: bool, rig: dict) -> list:
    clocks, tim = machine_clocks(np.random.default_rng(SEED), 6)
    plant = (_Stepwise if stepwise else Plant)(None, clocks=clocks)
    m = CMachine(plant=plant, seed=SEED, tim=tim, usb=True, jitter=STEADY).boot()
    host = Host(rig, RATE)
    m.calibrate_host(host)
    run = Runner(host, m)
    run.advance(plant.t + REST)
    out = []
    for target in (TO, FROM):  # a move out, then a move home
        start = host.setpoint.copy()
        host.mode = Follow(lambda t, a=start, b=target: along(a, b, t / MOVE_S), MOVE_S)
        run.advance(plant.t + MOVE_S + 0.5)
        out.append(_state(m, host, plant))
    return out


def _state(m, host, plant) -> dict:
    st = m.status()
    d = {k: getattr(plant.d, k).tobytes() for k in ("qpos", "qvel", "act", "qacc_warmstart")}
    d["drives"] = [
        (dv.enabled, dv.tripped, dv.theta, dv.omega, dv.zero_at, dv.delta, dv.heard, dv.dropped) for dv in plant.drives
    ]
    d["fw"] = (st.state, st.drives, st.fault, st.q.tobytes(), st.t.tobytes(), st.now)
    d["setpoint"] = host.setpoint.tobytes()
    return d


def test_the_batched_live_session_is_the_stepwise_one_bit_for_bit(rig_json):
    batched, stepwise = _session(False, rig_json), _session(True, rig_json)
    assert len(batched) == len(stepwise) == 2
    for a, b in zip(batched, stepwise, strict=True):
        assert a == b
