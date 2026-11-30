"""The virtual G474 (host/firmware.py) through host/machine.py SimMachine, with
the host (host/host.py) driving it as on the real machine: power-up on the
stops, enable, release, E-stop, a stall trip and its clear, a silent host."""

import numpy as np
import pytest

from balance import fwread
from balance.plant import Plant
from host import report
from host.firmware import Calibration
from host.fwboot import STALL_ERR, STALL_TIME
from host.fwreads import ROTATION
from host.host import Follow, Host
from host.machine import SimMachine
from host.runner import Runner
from tests.conftest import cold_clocks
from tests.built import SAG_TOL, held

ABS0 = np.linspace(0.3, 5.9, 6)  # each drive's magnet at pose 0: the factory's 0x35 there (the calibration)


def _landed():
    """An unpowered machine left to fall onto its stops: (plant, crank angles there)."""
    p = Plant(None, powered=False, abs0=ABS0)
    p.advance(1.5)
    return p, p.cranks()[0] - p.q0


def _cold(off=0.0):
    p, land = _landed()
    host = Host(p.rig, 800.0)
    run = Runner(host, SimMachine(p, cal=Calibration(ABS0, land + off)))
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


def test_before_its_boot_the_machine_knows_nothing_of_the_plant_but_its_calibration():
    p, land = _clocked()
    p.cranks = lambda: pytest.fail("the firmware read the plant's truth")  # the encoders' truth, for the plant only
    host = Host(p.rig, 800.0)
    bad = Calibration(ABS0 + 0.2, land)  # the factory's 0x35 at pose 0 off by 0.2 rad of motor
    run = Runner(host, SimMachine(p, cal=bad))
    st = run.machine.status()
    assert np.isnan(st.q).all() and np.isnan(st.t).all()  # no reads, no position: nothing known yet
    run.step()
    assert host.lost and "booting" in host.lost and host.enc is not None and report._known(host.enc.q) is None  # the pages get none
    while run.machine.fw.state == "booting":
        run.step()
    del p.cranks
    st = run.machine.status()
    assert st.state == "off" and np.allclose(st.q, land - 0.2 / p.ratio, atol=1e-3)  # the origin is the calibration's
    with pytest.raises(ValueError, match="factory calibration"):
        SimMachine(Plant(None, powered=False))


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
    assert np.abs(p.pose() - held(np.zeros(6))).max() < SAG_TOL  # pose 0, held up by the drives (less the sag)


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
    bad = q0.copy()  # the host is bypassed: one crank told far into its stop
    bad[0] += np.sign(q0[0]) * 1.0  # further the way it fell: into the stop it lies on
    for _ in range(int(0.4 / p.m.opt.timestep)):
        fw.usb(bad)
        run.machine.step()
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and st.drives[0] == "tripped" and "stall" in st.fault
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
    assert st.state == "fault" and st.fault is not None and "silent" in st.fault
    assert np.abs(p.pose() - held).max() < 0.1 and all(dv.enabled for dv in p.drives)
    assert not any(dv.stopped for dv in p.drives)  # the heartbeat kept 0x98 fed


def test_power_commands_a_state_does_not_take_are_refused():
    p, host, run = _cold()
    for action, match in (("release", "not while off"), ("stop", "not while off"), ("fly", "power 'fly'")):
        with pytest.raises(ValueError, match=match):
            run.machine.power(action)


def _clocked():
    clocks = cold_clocks()
    p = Plant(None, powered=False, abs0=ABS0, clocks=clocks)
    p.advance(1.5)
    return p, p.cranks()[0] - p.q0


def _wiretap(fw):
    """Every frame each bus carries: (t queued, data bytes). A read as data (balance/fwread.py: its reply
    queued by the plant's kernel) logs its request and the answer its register gets."""
    seen = [[] for _ in fw.bus]
    for b, log in zip(fw.bus, seen, strict=True):
        b.send = lambda t, n, fn, send=b.send, log=log: (log.append((t, n)), send(t, n, fn))[1]
        b.send_kind = lambda t, n, kind, leg, k, p1, p2, sk=b.send_kind, log=log: (
            log.extend([(t, n), (t, fwread.ANSWER[int(p2)])]), sk(t, n, kind, leg, k, p1, p2))[1]
    return seen


def test_the_boot_reads_0x9d_back_writes_it_only_if_it_differs_then_0x98_and_0x35_each_its_own_frame():
    took = {}
    for written in (False, True):
        p, land = _clocked()
        if written:  # booted before: 0x9D already in the drives' flash
            for dv in p.drives:
                dv.stall_err, dv.stall_time = STALL_ERR, STALL_TIME
        t0 = p.t
        run = Runner(Host(p.rig, 800.0), SimMachine(p, cal=Calibration(ABS0, land)))
        seen = _wiretap(run.machine.fw)
        while run.machine.fw.state == "booting":
            run.step()
        took[written] = p.t - t0
        for log in seen:  # per bus, three drives: 0x00·0x9D 3 → 7, [0x9D 7 → 3,] 0x98 6 → 3, 0x35 2 → 8, 0x92 2
            sizes = sorted(n for _, n in log)
            assert sizes == sorted([3, 7] * 3 + ([] if written else [7, 3] * 3) + [6, 3] * 3 + [2, 8] * 3 + [2] * 3)
        assert run.machine.status().state == "off" and np.abs(run.machine.status().q - land).max() < 1e-3
    assert took[False] - took[True] > 5.4e-3  # the flash write: its reply 5.4 ms after it is sent (C4)


def test_over_two_can_buses_it_boots_drives_and_loads_each_bus_35_percent():
    p, land = _clocked()
    host = Host(p.rig, 800.0)
    run = Runner(host, SimMachine(p, cal=Calibration(ABS0, land)))
    fw = run.machine.fw
    assert fw.bus is not None and [b.legs for b in fw.bus] == [(0, 1, 2), (3, 4, 5)]
    run.advance(p.t + 0.05)
    st = run.machine.status()
    assert st.state == "off" and np.abs(st.q - land).max() < 1e-3
    run.machine.power("enable")
    run.advance(p.t + 0.2)
    assert run.machine.status().state == "on"
    start = host.setpoint.copy()
    host.mode = Follow(lambda s: start * max(0.0, 1 - s / 1.5), 1.5)
    t0, used, rot0 = p.t, [b.bits for b in fw.bus], fw.rot.copy()
    fw.log(100_000)  # every frame the G474 sends, the kernel's gap reads too (host/fwkernel.py log)
    run.advance(p.t + 2.0)
    load = [(b.bits - u) / (p.t - t0) for b, u in zip(fw.bus, used, strict=True)]
    assert np.allclose(load, 0.35, atol=0.02)  # F5 1 of 3 ticks (335 Hz) + reads 100 Hz, three drives (§3)
    asked = [0] * len(fw.bus)
    for i, _, n, *_ in fw.logged():
        asked[fw.bus_k[int(i)]] += n == 2
    flags = [0] * len(fw.bus)  # the registers asked, by the rotation (no check waits: none out of turn)
    for i in range(p.n):
        flags[fw.bus_k[i]] += sum(ROTATION[r % len(ROTATION)] != "pos" for r in range(rot0[i], fw.rot[i]))
    for k in range(len(fw.bus)):  # each read its own frame: a 2-byte request, answered by 0x31 (8 bytes) or a flag (3)
        # (283 and 100 are the design's: a bus whose drives' reads meet within the stagger (fwslots STAGGER) loses up to 5 % / 10 % of them
        # to the yield, by the ticks' phases and where each drive's pattern started: 269 and 90 on bus 0 when it enables F3 1 first, then 0x92)
        assert asked[k] / (p.t - t0) == pytest.approx(283, rel=0.08) and flags[k] / (p.t - t0) == pytest.approx(100, rel=0.12)
    assert not any(dv.dropped for dv in p.drives)  # 435 frames/s against a tick of 1005: no backlog, no loss (C1)
    assert fw.locked().all() and fw.skips.sum() == 0  # each drive on its own tick, learned while off (host/fwsend.py)
    assert np.abs(p.pose() - held(np.zeros(6))).max() < SAG_TOL and np.isnan(fw.asked).sum() >= 4  # pose 0; requests answered
    z = p.pose()[2]
    run.machine.power("release")
    run.advance(p.t + 1.0)
    assert run.machine.status().state == "off" and p.pose()[2] < z - 15


def test_a_lost_f3_1_is_asked_again_and_a_drive_that_never_takes_it_faults():
    from host.fwpower import ENABLE_TRIES

    def lose(dv, n):  # the drive drops its next n F3 1 (a frame lost on a loaded bus)
        take, left = dv.f3, [n]

        def f3(t, on):
            if on and left[0] > 0:
                left[0] -= 1
                return None
            return take(t, on)
        dv.f3 = f3

    p, host, run = _cold()
    lose(p.drives[2], ENABLE_TRIES)  # the first F3 1 and every retry but the last
    run.machine.power("enable")
    run.advance(p.t + 0.4)
    assert run.machine.status().state == "on" and p.drives[2].enabled

    run.machine.power("release")
    run.advance(p.t + 0.4)
    assert run.machine.status().state == "off"
    lose(p.drives[4], ENABLE_TRIES + 1)
    run.machine.power("enable")
    run.advance(p.t + 0.5)
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "legs [4] did not take F3 1" in st.fault
