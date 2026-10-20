"""The G474's power states (host/fwpower.py) on the live machine's path: clocked
drives over the three CAN buses. Every fault has a way out; clear only
undoes stall trips; nothing fails silently."""

import numpy as np
import pytest

from balance.plant import Plant
from host.firmware import Calibration
from host.host import Host
from host.machine import SimMachine
from host.runner import Runner

ABS0 = np.linspace(0.3, 5.9, 6)  # each drive's magnet at pose 0: the factory's 0x35 there (the calibration)


@pytest.fixture(scope="module")
def landed():
    rng = np.random.default_rng(3)
    clocks = [(0.995e-3 * (1 + rng.uniform(-0.005, 0.005)), rng.uniform(0, 0.995e-3)) for _ in range(6)]
    p = Plant(None, powered=False, abs0=ABS0, clocks=clocks)
    p.advance(1.5)
    return clocks, p.snapshot(), p.cranks()[0] - p.q0


def _machine(landed, enable=True):
    clocks, snap, land = landed
    p = Plant(None, powered=False, abs0=ABS0, clocks=clocks)
    p.restore(*snap)
    host = Host(p.rig, 800.0)
    run = Runner(host, SimMachine(p, cal=Calibration(ABS0, land)))
    run.advance(p.t + 0.05)
    if enable:
        run.machine.power("enable")
        run.advance(p.t + 0.2)
        assert run.machine.status().state == "on"
    return p, run, run.machine.fw


def _steps(run, p, seconds, usb=None):
    for _ in range(int(seconds / p.m.opt.timestep)):
        if usb is not None:
            run.machine.fw.usb(usb)
        run.machine.step()


def _trip(run, p, host_q):
    bad = host_q.copy()
    bad[0] += np.sign(host_q[0]) * 1.0  # into the stop it lies on
    _steps(run, p, 0.4, usb=bad)
    st = run.machine.status()
    assert st.state == "fault" and st.drives[0] == "tripped"


def test_a_stall_trip_clears_over_the_buses(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    run.machine.power("clear")
    _steps(run, p, 0.3)
    assert fw.asked[0] != fw.asked[0]  # no request to the cleared leg in its deaf window (§6)
    _steps(run, p, 1.3)
    st = run.machine.status()
    assert st.state == "stopped" and st.drives == ("on",) * 6 and st.fault is None


def test_a_leg_that_does_not_re_enable_ends_in_fault_and_release_is_the_way_out(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    p.drives[0].clear = lambda t: None  # the 0x3D is lost
    run.machine.power("clear")
    _steps(run, p, 1.6)
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "did not re-enable" in st.fault
    with pytest.raises(ValueError, match="not only stall trips"):
        run.machine.power("clear")
    run.machine.power("release")
    _steps(run, p, 0.2)
    assert run.machine.status().state == "off" and not any(dv.enabled for dv in p.drives)


def test_a_failure_while_clearing_is_not_swallowed(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    run.machine.power("clear")
    _steps(run, p, 0.5)
    fw._fail("leg 3: something else")
    _steps(run, p, 1.2)
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "something else" in st.fault


def test_a_fault_that_is_no_trip_is_released_not_cleared_and_stop_ends_its_heartbeat(landed):
    p, run, fw = _machine(landed)
    _steps(run, p, 0.4)  # the host is silent
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "silent" in st.fault
    with pytest.raises(ValueError, match="Release, then Enable"):
        run.machine.power("clear")
    run.machine.power("stop")
    t = fw.f5_t
    _steps(run, p, 0.1)
    assert fw.braked and fw.f5_t == t  # braked and holding: no hold heartbeat on top of the F7
    assert all(dv.enabled for dv in p.drives)  # the reads keep 0x98 fed
    run.machine.power("release")
    _steps(run, p, 0.2)
    assert run.machine.status().state == "off"


def test_three_requests_unanswered_in_a_row_fault_one_does_not(landed):
    p, run, fw = _machine(landed)
    p.drives[2].request = lambda t, fn: None  # leg 2 stops answering reads
    _steps(run, p, 0.2, usb=run.host.q.copy())
    assert run.machine.status().state == "on" and fw.misses[2] == 1  # given up once, asked again
    _steps(run, p, 0.35, usb=run.host.q.copy())
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "no reply 3×" in st.fault


def test_a_drive_disabled_while_on_is_a_fault(landed):
    p, run, fw = _machine(landed)
    p.drives[3].enabled = False  # 0x3A = 0 without a trip
    _steps(run, p, 0.1, usb=run.host.q.copy())  # 0x3A comes every 60 ms of the rotation, then 0x3E: not a trip
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "leg 3: disabled" in st.fault


def test_a_release_right_after_an_enable_and_a_stop_goes_out_on_time(landed):
    p, run, fw = _machine(landed, enable=False)
    run.machine.power("enable")
    _steps(run, p, 0.01)
    run.machine.power("stop")  # the enable's check (SETTLE, 50 ms) still pending
    run.machine.power("release")
    _steps(run, p, 0.02)  # its F3 0s RELEASE_AFTER (10 ms) later, not behind that check
    assert run.machine.status().state == "off" and not any(dv.enabled for dv in p.drives)


def test_enable_waits_for_rest(landed):
    p, run, fw = _machine(landed, enable=False)
    p.d.qvel[:] = 0
    fw.qd[1] = 1.0  # the last reads saw it moving (a release just now)
    with pytest.raises(ValueError, match="moving"):
        run.machine.power("enable")


def test_a_failed_boot_cannot_be_released_into_off(landed):
    clocks, snap, land = landed
    p = Plant(None, powered=False, abs0=ABS0, clocks=clocks)
    p.restore(*snap)
    p.drives[4].request = lambda t, fn: None  # leg 4 never answers its 0x35
    run = Runner(Host(p.rig, 800.0), SimMachine(p, cal=Calibration(ABS0, land)))
    run.advance(p.t + 0.6)
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "no reply" in st.fault
    with pytest.raises(ValueError, match="power-cycle"):
        run.machine.power("release")


def test_a_leg_still_tripped_after_a_release_is_cleared_while_off(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    run.machine.power("release")
    _steps(run, p, 0.3)
    st = run.machine.status()
    assert st.state == "off" and st.drives[0] == "tripped" and st.fault is None
    with pytest.raises(ValueError, match="Clear first"):
        run.machine.power("enable")
    run.machine.power("clear")
    _steps(run, p, 1.6)
    st = run.machine.status()
    assert st.state == "off" and st.drives == ("off",) * 6 and not any(dv.enabled for dv in p.drives)
    run.machine.power("enable")
    _steps(run, p, 0.2, usb=run.host.q.copy())
    assert run.machine.status().state == "on"


def test_a_stop_during_clearing_stands_when_the_clear_fails(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    p.drives[0].clear = lambda t: None  # the 0x3D is lost
    run.machine.power("clear")
    _steps(run, p, 0.3)
    run.machine.power("stop")
    _steps(run, p, 1.3)
    assert run.machine.status().state == "fault" and fw.braked  # the E-stop is not undone by the hold heartbeat


def _cold(landed, leg: int = 0, **patch):
    """A cold machine, drive `leg`'s methods replaced by patch[name](real method)."""
    clocks, snap, land = landed
    p = Plant(None, powered=False, abs0=ABS0, clocks=clocks)
    p.restore(*snap)
    for name, wrap in patch.items():
        setattr(p.drives[leg], name, wrap(getattr(p.drives[leg], name)))
    return p, Runner(Host(p.rig, 800.0), SimMachine(p, cal=Calibration(ABS0, land))), land


def test_a_boot_request_given_up_on_is_asked_again(landed):
    for name, nth in (("request", 2), ("set_stall", 1)):  # its 0x35 (the 0x00 read is the first), its 0x9D write
        seen = []

        def lose(real, nth=nth, seen=seen):  # the nth is lost
            def call(t, *a):
                seen.append(t)
                if len(seen) != nth:
                    real(t, *a)
            return call
        p, run, land = _cold(landed, 4, **{name: lose})
        run.advance(p.t + 0.4)
        st = run.machine.status()
        assert len(seen) > nth and st.state == "off" and np.abs(st.q - land).max() < 1e-3, name
        assert run.machine.fw.rewrites[4] == (name == "set_stall")  # a lost write: read back first, then again


def test_a_drive_that_never_answers_its_0x9d_write_fails_the_boot(landed):
    p, run, _ = _cold(landed, 1, set_stall=lambda real: lambda t, *a: None)
    run.advance(p.t + 0.8)
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "leg 1: 0x9D write unanswered" in st.fault


def test_a_leg_that_goes_silent_while_clearing_ends_in_fault_judged_on_no_old_read(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    run.machine.power("clear")
    _steps(run, p, 1.0)
    p.drives[0].request = lambda t, fn: None  # the cleared leg stops answering
    _steps(run, p, 1.0)
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and "no reply" in st.fault  # not left clearing for ever
    assert "re-enable" not in st.fault and st.drives[0] == "off"  # no verdict, no 0x92 on a read from before
    assert "legs [0]: no 0x3A after 0x3D" in st.fault
    run.machine.power("release")  # accepted (the silent leg will fault it again: it still answers nothing)
    assert run.machine.status().state == "off"


def test_a_failure_while_clearing_from_off_names_itself_and_an_e_stop_stands_through_a_fault(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    run.machine.power("release")
    _steps(run, p, 0.3)
    run.machine.power("clear")  # from off: no fault text yet
    _steps(run, p, 0.5)
    fw._fail("leg 2: something else")
    _steps(run, p, 1.2)
    st = run.machine.status()
    assert st.state == "fault" and st.fault is not None and st.fault.startswith("leg 2: something else")
    p2, run2, fw2 = _machine(landed)
    _steps(run2, p2, 0.03, usb=run2.host.q + 0.1)  # moving: the F7 has something to brake
    t = fw2.f5_t
    run2.machine.power("stop")
    _steps(run2, p2, 0.02)
    assert all(dv.braking for dv in p2.drives)  # still braking (F7: ~0.1 s)
    fw2._fail("leg 1: stall trip (0x9D)", trip=True)  # a fault during the E-stop
    _steps(run2, p2, 0.1)
    assert fw2.braked and fw2.f5_t == t and not any(dv.braking for dv in p2.drives)  # the F7 ran out


def test_a_fault_in_a_stopped_state_reached_by_a_clear_keeps_the_hold_heartbeat(landed):
    p, run, fw = _machine(landed)
    _trip(run, p, run.host.q.copy())
    run.machine.power("clear")
    _steps(run, p, 1.6)
    assert fw.state == "stopped" and not fw.braked and fw.drives == ["on"] * 6  # no Stop was pressed
    fw._fail("leg 3: something else")
    t = fw.f5_t
    _steps(run, p, 0.05)
    assert fw.state == "fault" and fw.f5_t > t  # the drives hold where they stand
