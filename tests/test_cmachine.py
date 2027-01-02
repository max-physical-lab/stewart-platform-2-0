"""host/emu/cmachine.py CMachine: the G474's C firmware over the plant, stepped by a Runner (the simulated machine since E4 retired
the retired Python one: on 11-30 a full-speed move on the two ended 0.0014 mm apart, at most 0.47 mm / 0.15 deg during it)."""

import json

import numpy as np
import pytest

from host.rules.dynamics import Dynamics
from host.emu.cmachine import CMachine
from host.base.machines import const
from host.base.linkvocab import RATIO
from hw.ball import BALLS
from plant.plant import Plant
from host.session.host import Host
from hwc.serve.machine.modes import Follow
from host.rules.plan import budget, plan_move
from host.session.runner import Runner
from space.scene import ASSETS

RATE = 800
FROM, TO = np.zeros(6), np.array([15, -10, 12, 8, -5, 10.0])


@pytest.fixture(scope="module")
def rig():
    return json.loads((ASSETS / "rig.json").read_text())


def _run(rig):
    m = CMachine(
        plant=Plant(None, give=None), seed=0
    )  # (rigid: this is the drives' and the host's own error, not the 0.17 mm a tilted plate sags on its legs)
    plant, host = m.plant, Host(rig, RATE)
    m.calibrate_host(host)  # (the magnets' zero error: what a host's calibration holds)
    run = Runner(host, m)
    run.advance(plant.t + 0.5)
    dyn = Dynamics(rig)
    p = plan_move(dyn, budget(dyn, RATE), FROM, TO, 1)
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
    assert np.abs(m.plant.cranks()[0] - m.plant.q0).max() < np.radians(
        0.1
    )  # (the drives hold it where the fixture let it go)


def test_a_full_speed_move_on_the_c_firmware_ends_at_its_target(rig):
    m, poses = _run(rig)
    assert m.status().state == "on" and m.status().fault is None
    off = np.abs(poses[-1] - TO)
    assert (
        off[2] < 0.1 and np.delete(off, 2).max() < 0.01
    )  # mm, deg: z the drives' P droop under the plate (0.082, the rest ≤ 0.004: 12-01)


def test_an_enable_after_the_boot_makes_the_check_stroke():
    """The boot stands for a machine that is on already and leaves the check stroke out; every later Enable makes it, as the board's do (#341)."""
    m = CMachine(None, seed=5)
    m.boot()

    def rest(s: float) -> None:
        t0 = m.plant.t
        while m.plant.t < t0 + s:
            m.step()

    rest(0.5)  # (every leg read anew and at rest: a Release and an Enable are refused before that)
    m.power("release")
    rest(3.0)  # (let go, the platform sinks)
    assert m.status().state == "off"
    m.power("enable")
    t0 = m.plant.t
    while m.status().state != "on":
        assert m.plant.t < t0 + 10.0, m.status()
        m.step()
    assert m.plant.t - t0 > const("PROVE_T")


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
    for _ in range(
        2000
    ):  # 0.2 s: let go at the boot's end, it sags onto the drives; a read from before that is stale (0.25°)
        m.step()
    st = m.status()
    seen = st.q + np.array(m.calib.zero)  # what a host with the known (magnets') calibration reads
    crank = m.plant.cranks()[0] - m.plant.q0
    assert st.state == "on"
    np.testing.assert_allclose(seen - crank, -z, atol=np.radians(0.02))  # (the encoders' counts, and the hold's sag)
    with pytest.raises(ValueError):
        m.set_zero(np.zeros(6))  # booted: refused


def test_a_hidden_zero_that_carries_a_residue_across_the_single_turn_wrap_costs_no_whole_turn():
    """#442: the CONFIG's turns are in the host's frame (its zero error, less the hidden one), not the magnets' own half-turn window. A leg whose
    zero error sits near the window's edge and whose hidden zero moves it across (-10.8° less +1°, +10.8° less -1°) was a whole turn (22.5°) off
    the truth at the boot, held by the Enable gate: with the backlash on or off alike, it was the magnet draw and the level error, not the lash."""
    abs0 = np.zeros(6)
    abs0[:2] = RATIO * np.radians(
        [-10.8, 10.8]
    )  # the magnets' angles at pose 0: the zero error is these over the ratio, within half a turn
    abs0[2:] = RATIO * np.radians([0.0, 3.0, -5.0, 8.0])
    zero = np.radians([1.0, -1.0, 0.5, -0.5, 1.5, -1.5])
    for lash in (None, np.full(6, np.radians(1.2))):  # the backlash off and on
        plant = Plant(BALLS["golf"], lash=lash)
        for dv, a in zip(plant.drives, abs0, strict=True):
            dv.abs0 = float(a % (2 * np.pi))
        m = CMachine(plant=plant, booted=False)
        m.set_zero(zero)
        m.configure()
        d = (
            np.asarray(m.status().q) - m.truth()
        )  # the firmware's boot angles against where the encoders stand, in the host's frame
        assert np.abs(d).max() < np.radians(1.0), (
            lash is not None,
            np.degrees(d).round(2),
        )  # (the backlash's offset is up to 0.6°; a turn is 22.5°)


def test_an_injected_fault_holds_the_drives_on_and_enable_resumes_with_no_release():
    """#953: `power inject` is a fault with nothing wrong, through the firmware's one owner of faults: the drives stay enabled where they stand, nothing is released
    or braked on the wire, and Enable resumes (the way out of any fault that holds)."""
    m = CMachine(None, seed=4)
    for _ in range(2000):  # (at rest on the drives)
        m.step()
    assert m.status().state == "on"
    t0 = m.plant.t
    m.power("inject")
    for _ in range(1500):
        m.step()
    st = m.status()
    assert st.state == "fault" and st.fault is not None and "injected" in st.fault
    assert all(d == "on" for d in st.drives)
    with pytest.raises(ValueError, match="inject: not while fault"):
        m.power("inject")  # (a fault is not injected twice)
    m.power("enable")
    for _ in range(1500):
        m.step()
    st = m.status()
    assert st.state == "on" and st.fault is None and all(d == "on" for d in st.drives)
    assert [
        e for e in m.log if e[0] >= t0 and e[2] in ("f3", "f7")
    ] == []  # no drive was released or braked, then or when it resumed
