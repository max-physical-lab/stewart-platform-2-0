"""The virtual G474 (host/firmware.py) through host/machine.py SimMachine, with
the host (host/host.py) driving it as on the real machine: power-up on the
stops, enable, release, E-stop, a stall trip and its clear, a silent host."""

import numpy as np
import pytest

from balance.plant import Plant
from host.host import Follow, Host
from host.machine import SimMachine
from host.runner import Runner


def _landed():
    """An unpowered machine left to fall onto its stops: (plant, crank angles there)."""
    p = Plant(None, powered=False, abs0=np.linspace(0.3, 5.9, 6))
    p.advance(1.5)
    return p, p.cranks()[0] - p.q0


def _cold(off=0.0):
    p, land = _landed()
    host = Host(p.rig, 800.0)
    run = Runner(host, SimMachine(p, land=land + off))
    run.advance(p.t + 0.05)
    return p, host, run


@pytest.fixture(scope="module")
def landed():
    return _landed()


def test_a_cold_machine_boots_off_and_knows_where_it_lies(landed):
    _, land = landed
    for off in (-0.1, 0.1):  # the landing window: within half a motor turn of crank (11°)
        p, host, run = _cold(off=off)
        st = run.machine.status()
        assert st.state == "off" and st.drives == ("off",) * 6
        assert np.abs(st.q - land).max() < 1e-3  # the turn count resolved from 0x35
        assert np.abs(host.measured() - p.pose()).max() < 0.05  # the host's FK agrees with the plant
        assert p.pose()[2] < -10  # it lies on the stops, below home


def test_enable_holds_where_it_lies_then_the_host_takes_it_home():
    p, host, run = _cold()
    lying = p.pose()
    run.machine.power("enable")
    run.advance(p.t + 0.2)
    assert run.machine.status().state == "on" and host.resynced == 1
    assert np.abs(p.pose() - lying).max() < 0.2  # no jump: F5 here, at once
    start = host.setpoint.copy()
    host.mode = Follow(lambda s: start * max(0.0, 1 - s / 1.5), 1.5)
    run.advance(p.t + 2.0)
    assert np.abs(p.pose()).max() < 0.05  # home, held up by the drives


def test_release_lets_it_fall_back_onto_the_stops_and_is_refused_while_moving():
    p, host, run = _cold()
    run.machine.power("enable")
    run.advance(p.t + 0.2)
    start = host.setpoint.copy()
    host.mode = Follow(lambda s: start * max(0.0, 1 - s / 1.0), 1.0)
    run.advance(p.t + 0.5)
    with pytest.raises(ValueError, match="moving"):
        run.machine.power("release")
    run.advance(p.t + 1.0)
    z = p.pose()[2]
    run.machine.power("release")
    run.advance(p.t + 1.5)
    st = run.machine.status()
    assert st.state == "off" and not any(dv.enabled for dv in p.drives)
    assert p.pose()[2] < z - 10  # back down on the stops
    assert np.abs(host.setpoint - p.pose()).max() < 0.1  # the host follows the encoders while off


def test_stop_brakes_and_holds_and_enable_resumes_from_there():
    p, host, run = _cold()
    run.machine.power("enable")
    run.advance(p.t + 0.2)
    start = host.setpoint.copy()
    host.mode = Follow(lambda s: start * max(0.0, 1 - s / 0.6), 0.6)
    run.advance(p.t + 0.3)
    run.machine.power("stop")
    run.advance(p.t + 0.3)
    held = p.pose()
    run.advance(p.t + 0.5)
    assert run.machine.status().state == "stopped" and np.abs(p.pose() - held).max() < 0.05
    run.machine.power("enable")
    run.advance(p.t + 0.3)
    assert run.machine.status().state == "on" and host.resynced == 2
    assert np.abs(p.pose() - held).max() < 0.1  # resumed where it stood, no jump


def test_a_crank_driven_into_its_stop_trips_the_others_hold_and_clear_recovers():
    p, host, run = _cold()
    run.machine.power("enable")
    run.advance(p.t + 0.2)
    q0 = host.q.copy()
    fw = run.machine.fw
    with pytest.raises(ValueError, match="not while on"):
        run.machine.power("clear")
    host.mode = None  # the host is bypassed: one crank told far into its stop
    bad = q0.copy()
    bad[0] += np.sign(q0[0]) * 1.0  # further the way it fell: into the stop it lies on
    for _ in range(int(0.4 / p.m.opt.timestep)):
        fw.usb(bad)
        run.machine.step()
    st = run.machine.status()
    assert st.state == "fault" and st.drives[0] == "tripped" and "stall" in st.fault
    assert st.drives[1:] == ("on",) * 5
    run.machine.power("clear")
    assert run.machine.status().state == "clearing"
    for _ in range(int(1.6 / p.m.opt.timestep)):
        run.machine.step()
    st = run.machine.status()
    assert st.state == "stopped" and st.drives == ("on",) * 6 and st.fault is None
    assert all(dv.enabled for dv in p.drives)


def test_a_silent_host_is_a_fault_the_drives_hold():
    p, host, run = _cold()
    run.machine.power("enable")
    run.advance(p.t + 0.2)
    held = p.pose()
    for _ in range(int(0.4 / p.m.opt.timestep)):
        run.machine.step()  # no host frames
    st = run.machine.status()
    assert st.state == "fault" and "silent" in st.fault
    assert np.abs(p.pose() - held).max() < 0.1 and all(dv.enabled for dv in p.drives)
    assert not any(dv.stopped for dv in p.drives)  # the heartbeat kept 0x98 fed


def test_power_commands_a_state_does_not_take_are_refused():
    p, host, run = _cold()
    for action, match in (("release", "not while off"), ("stop", "not while off"), ("fly", "power 'fly'")):
        with pytest.raises(ValueError, match=match):
            run.machine.power(action)


def test_over_three_can_buses_it_boots_drives_and_loads_each_bus_47_percent():
    rng = np.random.default_rng(3)
    clocks = [(0.995e-3 * (1 + rng.uniform(-0.005, 0.005)), rng.uniform(0, 0.995e-3)) for _ in range(6)]
    p = Plant(None, powered=False, abs0=np.linspace(0.3, 5.9, 6), clocks=clocks)
    p.advance(1.5)
    land = p.cranks()[0] - p.q0
    host = Host(p.rig, 800.0)
    run = Runner(host, SimMachine(p, land=land))
    fw = run.machine.fw
    assert fw.bus is not None and [b.legs for b in fw.bus] == [(0, 1), (2, 3), (4, 5)]
    run.advance(p.t + 0.05)
    st = run.machine.status()
    assert st.state == "off" and np.abs(st.q - land).max() < 1e-3
    run.machine.power("enable")
    run.advance(p.t + 0.2)
    assert run.machine.status().state == "on"
    start = host.setpoint.copy()
    host.mode = Follow(lambda s: start * max(0.0, 1 - s / 1.5), 1.5)
    t0, used = p.t, [b.bits for b in fw.bus]
    run.advance(p.t + 2.0)
    load = [(b.bits - u) / (p.t - t0) for b, u in zip(fw.bus, used)]
    assert np.allclose(load, 0.47, atol=0.02)  # F5 800 Hz + reads 100 Hz, two drives (controller-g474.md §3)
    assert np.abs(p.pose()).max() < 0.05 and np.isnan(fw.asked).sum() >= 4  # home; requests answered
    z = p.pose()[2]
    run.machine.power("release")
    run.advance(p.t + 1.0)
    assert run.machine.status().state == "off" and p.pose()[2] < z - 15
