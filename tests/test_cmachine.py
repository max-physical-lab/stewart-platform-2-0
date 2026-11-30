"""host/emu/cmachine.py CMachine: the C firmware behind SimMachine's interface, stepped by a Runner (E4 P1, retiring host/firmware.py).

The same host, move and Runner on both machines (tests/test_host_motion.py's full-speed move): measured 11-30, the C machine ends
0.0014 mm from the Python one, and is at most 0.47 mm / 0.15 deg from it during the 0.16 s move (the two firmwares' F5 timing).
"""

import json

import numpy as np
import pytest

from balance.plant import Plant
from host.dynamics import Dynamics
from host.emu.cmachine import CMachine
from host.host import Follow, Host
from host.machine import SimMachine, machine_clocks
from host.plan import RPM_MAX, plan_move
from host.runner import Runner
from space.scene import ASSETS

RATE = 800
FROM, TO = np.zeros(6), np.array([15, -10, 12, 8, -5, 10.0])


@pytest.fixture(scope="module")
def rig():
    return json.loads((ASSETS / "rig.json").read_text())


def _run(rig, name):
    if name == "py":
        plant = Plant(None, clocks=machine_clocks(np.random.default_rng(0))[0])
        m, host = SimMachine(plant, speed=RPM_MAX), Host(rig, RATE)
    else:
        m = CMachine(None, seed=0)
        plant, host = m.plant, Host(rig, RATE)
        host.cal = np.array(m.calib.zero, float)  # (the magnets' zero error: what a host's calibration holds)
        host.trim = host.cal.copy()
    run = Runner(host, m)
    run.advance(plant.t + 0.5)
    p = plan_move(Dynamics(rig), RATE, FROM, TO, 1)
    host.mode = Follow(p, p.T)
    out, t0 = [], plant.t
    while plant.t < t0 + p.T + 0.5:
        run.advance(plant.t + 0.01)
        out.append(plant.pose().copy())
    return m, np.array(out)


def test_the_c_machine_boots_on_at_pose_0_and_holds_it():
    m = CMachine(None, seed=1)
    st = m.status()
    assert st.state == "on" and st.fault is None and all(d == "on" for d in st.drives)
    assert np.abs(m.plant.cranks()[0] - m.plant.q0).max() < np.radians(0.1)  # (the drives hold it where the fixture let it go)


def test_a_full_speed_move_on_the_c_firmware_is_the_python_firmwares(rig):
    mp, a = _run(rig, "py")
    mc, b = _run(rig, "c")
    assert mp.status().state == mc.status().state == "on" and mc.status().fault is None
    n = min(len(a), len(b))
    d = np.abs(a[:n] - b[:n])
    assert d[:, :3].max() < 1.0 and d[:, 3:].max() < 0.3  # mm, deg: during the move (0.47, 0.15 measured)
    assert np.abs(a[n - 1] - b[n - 1]).max() < 0.01  # settled at the same pose (0.0014 measured)


def test_a_refused_power_command_is_the_firmwares_words():
    m = CMachine(None, seed=2)
    with pytest.raises(ValueError):
        m.power("clear")  # (nothing to clear on a machine that is on)


def test_a_hidden_zero_error_reads_as_the_python_firmwares():
    """SimMachine.set_zero: q = crank − zero, unknown to the host; on the C machine the magnets move by it before the boot."""
    z = np.radians([1.0, -2.0, 0.5, 0.0, 0.0, 3.0])
    m = CMachine(None, seed=3)
    m.set_zero(z)
    m.boot()
    for _ in range(2000):  # 0.2 s: let go at the boot's end, it sags onto the drives; a read from before that is stale (0.25°)
        m.step()
    st = m.status()
    seen = st.q + np.array(m.calib.zero)  # what a host with the known (magnets') calibration reads
    crank = m.plant.cranks()[0] - m.plant.q0
    assert st.state == "on"
    np.testing.assert_allclose(seen - crank, -z, atol=np.radians(0.02))  # (the encoders' counts, and the hold's sag)
    with pytest.raises(ValueError):
        m.set_zero(np.zeros(6))  # booted: refused
