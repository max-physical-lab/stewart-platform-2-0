"""The real link end to end without hardware: the host's real-machine code (host/rtclient/machine.py, host/served/rtrun.py,
host/served/realsession.py) over a pty to the emulated G474 (host/emu/emulator.py: the C firmware over the MuJoCo plant, in its own
process). Link time runs at SCALE of wall time on both sides (host/base/clock.py Clock), so a loaded computer keeps up; every
time below is link seconds. Loads the simulator twice (this process's twin for Balance, the emulator's plant): in the lane
with n = 2."""

import math
import os
import signal
import time

import numpy as np
import pytest

from host.base.rate import HOST_HZ
from host.rtclient.machine import RtMachine
from host.served import jobs
from tests.emufix import booted_session, cold_fixture
from tests.livestub import started
from tests.realws import enable_at_rest


cold = cold_fixture("cold")


@pytest.fixture(scope="module")
def booted():
    s = booted_session()
    yield s
    s.close()


def _journaled(s, tmp_path):
    """This session's own journal (a fresh file for this test), returned for one-line attaching."""
    s.journal = jobs.Journal(tmp_path / "jobs.jsonl")
    return s


def _power_rows(s) -> bool:
    """#2046: the journal's power rows say an Enable happened and no Release followed (checked in that order)."""
    power = s.journal.recent(50)["power"]
    assert any(r["action"] == "enable" for r in power), power  # (first: an Enable row is really there)
    assert "release" not in [r["action"] for r in power]
    return True


def _pose(s):
    with s.runner.lock:
        return s.host.measured().copy()


def _stop_with_the_drives_off(s) -> None:
    """A Stop with the drives off (#1510): nothing to brake, so its goal is met, and a stop is never refused (verbtable `stop`). The G474
    answers "stop: not while off" (fw_power.c). The daemon answers the call and logs those words as a stop_refused row (parity
    log:stop_refused: the safety part, kept); the Python runner raises them (that raise is dropped at B1, #1303). The drives stay off."""
    if isinstance(s.machine, RtMachine):
        log = s.machine.log
        rows = len(log.events("stop_refused"))
        s.drive_power("stop")  # answered: no raise
        end = s.clock.now() + 5.0
        while len(log.events("stop_refused")) == rows and s.clock.now() < end:
            s.clock.sleep(0.01)
        got = log.events("stop_refused")[rows:]
        assert got and "stop: not while off" in got[0]["why"], got
    else:
        with pytest.raises(ValueError, match="stop: not while off"):
            s.drive_power("stop")  # the G474's refusal, over the wire, as the simulator raises it
    st = s.status()
    assert st.state == "off" and set(st.drives) == {"off"}, st


@pytest.mark.usefixtures("patient_emulator")
def test_a_cold_machine_boots_enables_holds_where_it_lies_stops_and_resumes(cold, tmp_path):
    s = _journaled(cold, tmp_path)
    assert s.wait("off", 60), s.status()  # booting: the G474 finds its origins from its calibration, the drives read
    st = s.status()
    assert st.fault is None and np.isfinite(st.q).all() and set(st.drives) == {"off"}
    s.clock.sleep(0.5)
    assert s.host.lost is None and s.host.power == "off"
    # the encoders' zero error is the emulator's (its calibration), taken out of the reads: the plate lies as it landed, level and centred
    # (seed 0: cranks ±0.229 rad); with the store's zero (0) the host saw it 10.5 mm, 4° off and outside the motion space (11-30)
    assert (
        s.host.cal is not None
        and np.allclose(s.host.cal, s.emulator.calib.zero_error)
        and np.abs(s.host.cal).max() > 0.01
    )
    lay = _pose(s)
    assert np.abs(lay[:2]).max() < 0.5 and np.abs(lay[3:5]).max() < 0.3, lay
    _stop_with_the_drives_off(s)
    before = _pose(s)
    enable_at_rest(s)
    assert s.wait("on", 30), s.status()
    s.clock.sleep(1.0)
    drift = np.abs(_pose(s) - before)
    assert drift[:3].max() < 1.0 and drift[3:].max() < 0.2, (
        drift
    )  # held where it lay: Hold(measured) (host/session/host.py)
    assert s.host.resynced >= 1
    s.drive_power("stop")
    assert s.wait("stopped", 10)
    enable_at_rest(s)  # resume from the brake
    assert s.wait("on", 10)
    assert s.machine.stats["losses"] == 0
    assert (
        math.isfinite(s.host.sync.theta) and s.host.sync.theta != 0.0
    )  # the G474's clock mapped (host/clock/model.py)
    print(
        "\nLINK-EVIDENCE tick", s.runner.jitter(), "link", s.machine.stats, "theta", s.host.sync.theta
    )  # pytest -s: numbers for the docs
    kinds = [e["kind"] for e in s.log.events()]
    assert kinds.count("state") >= 4 and _power_rows(s)  # (#2046: the journal's rows, not the log's empty `power` kind)


@pytest.mark.timing  # a speed claim: the host loop keeps its 800 Hz schedule and the emulator's uplink is read before its ring overwrites a frame; a loaded or paused computer breaks both (#411: 52 ticks, a bad frame): oscar's clock
def test_the_host_loop_keeps_its_schedule_and_no_uplink_frame_is_cut(cold):
    """What the cold test used to count over its whole run: a window of the link on a quiet computer. The host ticks (an 800 Hz loop in link
    time) with under 5 % of them a period late, and no STATUS reaches the host cut or corrupt (a pause of the reader lets the emulated G474's
    ring overwrite a frame: `bad`, the G474's own behaviour, not a link defect)."""
    s = cold
    assert s.wait(("off", "on", "stopped"), 60), s.status()
    mark, bad = s.runner.mark(), s.machine.stats["bad"]
    s.clock.sleep(2.0)
    j = s.runner.since(mark)
    assert j["ticks"] > 100 and j["overruns"] < j["ticks"] * 0.05, (
        j
    )  # (the lateness is this computer's: reported in j, not bounded)
    assert s.machine.stats["bad"] == bad and s.machine.stats["losses"] == 0


def test_balance_hold_then_a_lost_uplink_is_a_safe_stop_and_a_dead_g474_a_fault_not_a_crash(booted, tmp_path):
    s = _journaled(booted, tmp_path)
    assert s.wait("stopped", 30)  # (found on at connect: the host stopped it and does not resume by itself)
    enable_at_rest(s)  # the operator's: from the brake, holding where it stands
    assert s.wait("on", 30)
    from types import SimpleNamespace

    from host.session import automodes, modectx

    # a certified way home, then Balance (no ball: it levels the plate about home); built as the trial's Balance is (realmodes.start)
    ctx = modectx.from_real(SimpleNamespace(session=s), 1.0)
    with s.runner.lock:
        s.require_on()
    mode = automodes.build(ctx, "balance", s.way_home())
    started(s.runner, mode, lambda: automodes.rebase(mode, s.runner.next))
    with s.runner.lock:
        assert mode.approach is not None
        approach = mode.approach[0].T
    s.clock.sleep(approach + 1.5)
    with s.runner.lock:
        home = s._twin[0].home.copy()
    assert s.runner.failed is None, (s.runner.failed, s.log.events()[-8:])
    held = _pose(s)
    assert np.abs(held[:3] - home[:3]).max() < 1.0 and np.abs(held[3:5]).max() < 0.3, (
        held,
        home,
        s.report(),
        approach,
        s.log.events("lost"),
    )  # at home, level
    assert s.runner.failed is None and s.status().state == "on", (
        s.status().fault,
        [(e["kind"], e.get("why")) for e in s.log.events()[-12:]],
    )
    # the uplink goes silent (SIGUSR1: the emulated G474 keeps listening): the host sees a loss and stops the drives
    emu = s.emulator.proc
    trace = [("held", s.clock.now(), held.round(3).tolist())]
    for _ in range(5):  # (still: a second of Balance's own motion)
        s.clock.sleep(0.2)
        trace.append(("pre", s.clock.now(), _pose(s).round(3).tolist()))
    os.kill(emu.pid, signal.SIGUSR1)
    # not until `losses` counts it: the daemon counts first, then writes its stop (10 ms), then says the link is down
    assert s.wait("fault", 10)
    assert s.machine.stats["losses"] == 1
    st = s.status()
    assert st.state == "fault" and st.fault and "link lost" in st.fault
    s.clock.sleep(0.05)
    assert s.host.power == "fault"  # the host follows the encoders, no longer driving
    seq = [
        e["kind"] for e in s.log.events() if e["kind"] in ("lost", "stop")
    ]  # (the first stop is the connect's: found on)
    assert seq[seq.index("lost") :][:2] == ["lost", "stop"]
    trace.append(("lost", s.clock.now(), _pose(s).round(3).tolist()))
    os.kill(emu.pid, signal.SIGUSR1)  # it comes back
    assert s.wait("stopped", 30), s.status()
    trace.append(
        ("stopped", s.clock.now(), _pose(s).round(3).tolist())
    )  # braked and holding: the stop reached it; never enabled again by the host
    assert s.status().fault is None and set(s.status().drives) == {"on"} and s.machine.stats["reconnects"] == 1
    _power_rows(s)  # (#2046: the journal's rows)
    s.clock.sleep(1.0)
    trace.append(("after", s.clock.now(), _pose(s).round(3).tolist()))
    print("\nTRACE", *trace, sep="\n  ")
    drift = np.abs(_pose(s) - held)
    assert drift[:3].max() < 1.0 and drift[3:].max() < 0.3, drift  # the platform stayed where it was
    # the G474 dies: faults, no exception in the tick loop, the reconnect keeps trying
    emu.kill()
    emu.wait()
    end = time.monotonic() + 30
    while s.status().state != "fault" and time.monotonic() < end:
        time.sleep(0.02)
    fault = s.status().fault
    assert s.status().state == "fault" and fault and "link lost" in fault
    ticks = s.runner.ticks
    s.clock.sleep(1.0)
    assert s.runner.ticks > ticks + 20 and s.runner.failed is None
    assert s.machine.log.events("reconnect_failed")


@pytest.mark.timing  # a speed claim (#406): at the wall clock (scale 1, the SIM hub's) the emulated machine keeps real time with the host's 800 Hz loop
def test_at_the_wall_clock_the_emulated_machine_keeps_real_time_and_the_host_keeps_800_hz():
    """The SIM hub runs at scale 1: the emulator keeps up with the wall clock (link s per wall s ≥ 0.98), and the host ticks 800 times per link s,
    with under 5 % of them a period late. Over 4 link s of an enabled machine. Measured on
    felix, 381092c32: 800 ticks per link s, 0 overruns, the emulator's rt 1.00; at 8ba396fe the host spent 1.4 ms a tick (113 % of a core)."""
    s = booted_session(scale=1.0)
    try:
        assert s.wait(("off", "on", "stopped"), 120), s.status()
        enable_at_rest(s)
        assert s.wait("on", 60), s.status()
        s.clock.sleep(1.0)
        t0, mark, l0 = time.perf_counter(), s.runner.mark(), s.clock.now()
        s.clock.sleep(4.0)
        link, wall = s.clock.now() - l0, time.perf_counter() - t0
        j = s.runner.since(mark)
        assert link >= 0.98 * wall and j["ticks"] >= 0.95 * HOST_HZ * link and j["overruns"] < j["ticks"] * 0.05, (
            link,
            wall,
            j,
        )
    finally:
        s.close()
