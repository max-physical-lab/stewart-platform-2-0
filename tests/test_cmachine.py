"""host/emu/cmachine.py CMachine: the G474's C firmware over the plant, stepped by a Runner (the simulated machine since E4 retired
the retired Python one: on 11-30 a full-speed move on the two ended 0.0014 mm apart, at most 0.47 mm / 0.15 deg during it)."""

import json

import numpy as np
import pytest

from host.rules.dynamics import Dynamics
from host.emu.cmachine import CMachine
from host.session.host import Follow, Host
from host.rules.plan import plan_move
from host.session.runner import Runner
from space.scene import ASSETS

RATE = 800
FROM, TO = np.zeros(6), np.array([15, -10, 12, 8, -5, 10.0])


@pytest.fixture(scope="module")
def rig():
    return json.loads((ASSETS / "rig.json").read_text())


def _run(rig):
    m = CMachine(None, seed=0)
    plant, host = m.plant, Host(rig, RATE)
    m.calibrate_host(host)  # (the magnets' zero error: what a host's calibration holds)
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


def test_a_full_speed_move_on_the_c_firmware_ends_at_its_target(rig):
    m, poses = _run(rig)
    assert m.status().state == "on" and m.status().fault is None
    off = np.abs(poses[-1] - TO)
    assert off[2] < 0.1 and np.delete(off, 2).max() < 0.01  # mm, deg: z the drives' P droop under the plate (0.082, the rest ≤ 0.004: 12-01)


def test_a_refused_power_command_is_the_firmwares_words():
    m = CMachine(None, seed=2)
    with pytest.raises(ValueError):
        m.power("clear")  # (nothing to clear on a machine that is on)


def test_a_hidden_zero_error_reads_as_the_encoders_do():
    """set_zero: q = crank − zero, unknown to the host: the magnets moved by it before the boot."""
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
