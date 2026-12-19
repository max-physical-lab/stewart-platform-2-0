"""#1513: after a G474 reboot the CONFIG names the keeper's reference (host/safety/lastpose.py `boot_ref`), on both runners. The firmware
picks each leg's whole turn nearest that reference (firmware/g474/core/fw_turn.c), so a reference that did not follow a rezero brings a
leg back a whole turn off. The Python link asks `boot_ref` at each CONFIG (host/link/linkcore.py); sp2-daemon holds the reference the host
last sent it (host/rtclient/machine.py `refresh_ref`, rtcore/crates/sp2-daemon/src/serial_io.rs `set_q_ref`). A relabel with the drives
off is counted on both (#1507: the daemon's `relabels`, host/rtclient/machine.py `jumps`), so the keeper never takes it as the reference."""

import math
from contextlib import contextmanager

import pytest

from host.calrun import rezero
from host.link.calmodel import TURN
from host.machine.machine import check_enable  # one whole turn of a drive's count, in crank rad (the single definition)
from host.rtclient.machine import RtMachine
from host.rules.opening import Opening
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import verify_zeros
from tests.emufix import restart_keeper

SEED_TRUTH_LEG3 = math.radians(1.4)


@contextmanager
def _opened(rtcore: str, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_RTCORE", rtcore)
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.opened(machsel.parse("emu"), Opening(scale=0.25, powered=True))
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(params=["0", "1"], ids=["python", "daemon"])
def sim_hub(request, tmp_path, monkeypatch):
    with _opened(request.param, tmp_path, monkeypatch) as s:
        yield s


@pytest.fixture
def python_hub(tmp_path, monkeypatch):
    with _opened("0", tmp_path, monkeypatch) as s:
        yield s


@pytest.fixture
def daemon_hub(tmp_path, monkeypatch):
    with _opened("1", tmp_path, monkeypatch) as s:
        assert isinstance(s.machine, RtMachine)
        yield s


def test_after_a_rezero_a_clean_g474_reboot_brings_every_leg_back_to_its_angle(sim_hub):
    s = sim_hub
    s.clock.sleep(5.0)
    truth = s.machine.status().q.copy()
    truth[3] = SEED_TRUTH_LEG3
    rezero.rezero(
        s, truth, [3]
    )  # leg 3 is relabelled by a whole turn: the reference the open started from is a turn off now
    verify_zeros(s)
    s.clock.sleep(0.3)
    before = s.machine.status().q.copy()
    s.emulator.command("reboot 2")  # no fault: the drives' counts are as they were
    assert s.wait("off", 30.0)
    s.clock.sleep(0.3)
    after = s.machine.status().q.copy()
    off = [round((a - b) / TURN, 2) for a, b in zip(after, before, strict=True)]
    assert all(abs(k) < 0.25 for k in off), f"a leg came back off by {off} turns (before {before}, after {after})"
    assert s.keeper.held is None, s.keeper.held


def _a_drives_off_relabel_is_never_taken(s: Session) -> None:
    """#1507: a whole-turn relabel with the drives off (the bench's CONFIG-window error at a G474 reboot) is counted on both runners, so the
    keeper stops following the reads: Enable is refused with the relabel's k, and the reference the next CONFIG names stays the keeper's.
    Were it taken from the relabelled reads (or followed into the file), a second reboot would pick one more turn away; a hub restart's new
    keeper judges the same file and refuses the same Enable."""
    assert s.keeper is not None and s.emulator is not None  # (an emu hub builds both)
    s.clock.sleep(5.0)
    truth = s.machine.status().q.copy()
    truth[3] = SEED_TRUTH_LEG3
    rezero.rezero(s, truth, [3])
    verify_zeros(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None
    s.emulator.command("fault 3 turn -1")  # the relabel: its count a whole turn off
    s.emulator.command("reboot 2")
    assert s.wait("off", 30.0)
    s.clock.sleep(0.3)
    first = s.machine.status().q.copy()
    told = [e for e in s.log.events("turn_jump") if 3 in e.get("legs", ())]
    assert told, "the relabel was not logged (turn_jump), as the Python runner logs it"
    check_enable(s.machine)  # #1559: a turn doubt is motion-only, so the gate does not refuse Enable; it sets the hold
    assert "continuity leg 3 k=-1" in (s.machine.hold_enable or "")
    s.emulator.command("reboot 2")  # no new fault: the CONFIG's reference alone picks the turn
    assert s.wait("off", 30.0)
    s.clock.sleep(0.3)
    second = s.machine.status().q.copy()
    off = [round((b - a) / TURN, 2) for a, b in zip(first, second, strict=True)]
    assert all(abs(k) < 0.25 for k in off), (
        f"the second reboot moved legs by {off} turns: the reference followed the relabel"
    )
    check_enable(s.machine)  # #1559: a turn doubt is motion-only, so the gate does not refuse Enable; it sets the hold
    assert "continuity leg 3 k=-1" in (s.machine.hold_enable or "")
    restart_keeper(
        s
    )  # a hub restart as the keeper sees it: a new one judges the file (boot_truth False, as on the bench)
    s.clock.sleep(0.3)
    check_enable(s.machine)  # #1559: a turn doubt is motion-only, so the gate does not refuse Enable; it sets the hold
    assert "continuity leg 3 k=-1" in (s.machine.hold_enable or "")
    assert s.machine.status().state != "on"


def test_a_drives_off_relabel_is_never_taken_as_the_reference_across_reboots_and_a_hub_restart_python(python_hub):
    _a_drives_off_relabel_is_never_taken(python_hub)


def test_a_drives_off_relabel_is_never_taken_as_the_reference_across_reboots_and_a_hub_restart_daemon(daemon_hub):
    """The daemon's arm: its relabel count (RtMachine `jumps`) and its `turn_jump` line (parity `log:turn_jump`)."""
    assert isinstance(daemon_hub.machine, RtMachine)
    _a_drives_off_relabel_is_never_taken(daemon_hub)
