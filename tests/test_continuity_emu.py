"""host/safety/lastpose.py on the emulated G474 (the C firmware on the crude plant, the drive models): the whole-turn check, the hold, its lift by a rezero.

The emulator's faults used here (host/emu/emulator.py `fault <leg> ...`, `reboot <cause>`): `mute` (a drive that does not answer), `restart` (a
drive whose supply was cut: its 0x31 reads 0 where its shaft stands), `turn <k>` (its count k whole turns off: the bench's CONFIG-window
error, injected on the counter because the emulator's CONFIG carries the host's own turns: the only added hook), and `reboot <cause>`
(an MCU reset)."""

import math
import os

import numpy as np
import pytest

from host.base.refused import Refused
from host.machine.machine import check_enable
from host.safety import continuity as c
from host.session import hostframe, machsel
from host.calrun import rezero
from host.served.realsession import Session
from host.calrun.rezero import TURN
from tests.calfixtures import board_calibrated, verify_zeros
from tests.emufix import SCALE, powered, restart_keeper, wait_booted
from tests.waiting import holds_within

ALL = 0x3F  # == host.link.wire.QOK_ALL
SEED_TRUTH_LEG3 = math.radians(1.4)  # the leg the bench read at +1.4 deg, the case the MCU reset flipped on the bench


@pytest.fixture
def emu(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.open(
        machsel.parse("emu"), scale=SCALE, emu=powered({"plant": "crude", "seed": 3}), prepare=False, continuity=True
    )
    try:
        yield s
    finally:
        s.close()


def _path(s) -> str:
    return s.keeper.path


def _read(s) -> np.ndarray:
    """The angles as the host reads them (STATUS q plus the encoders' zero error: what a rezero makes true)."""
    return s.machine.status().q + s.calib.zero_error


def _last(s) -> c.LastPose:
    lp = c.read_last_pose(_path(s), s.keeper.frame())
    assert lp is not None, "no last_pose.json in the frame"
    return lp


def _reboots(s) -> list[str]:
    return [x for x in s.report()["next"] if x.startswith("power reboot ")]


def test_no_last_q_fails_closed_then_seeds(emu):
    s = emu
    wait_booted(s)  # booted: off
    assert (
        s.keeper.held is not None and "no last_q — use cal vision-apply" in s.keeper.held
    )  # no file: held at open, never seeded by itself
    assert not os.path.exists(_path(s))
    check_enable(s.machine)  # #1559: the no-reference hold is motion-only; the gate sets it and does not refuse Enable
    assert "no last_q" in (s.machine.hold_enable or "")
    with (
        s.runner.lock
    ):  # (#389) the frame says it before Enable is pressed: its code, and its words for the page (host.power.held)
        # #1559, #1599: a turn doubt is motion-only, so the frame admits Enable (the motion gate refuses motion)
        assert hostframe.can(s.host, s.machine, "emu")["enable"] is None
        blk = hostframe.block(s.host, s.machine.status(), s.machine.hold_enable, silence=hostframe.NO_SILENCE)
        assert blk["power"]["held"] == s.keeper.held
    before = s.machine.status().q.copy()
    rezero.rezero(s, before, [0])  # a rezero commit is the one seed, and it lifts the hold
    verify_zeros(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None and s.machine.hold_enable is None
    lp = _last(s)
    f = s.keeper.frame()
    other = c.Frame(sign=f["sign"], turns=[t + 1 for t in f["turns"]], cal_rev=f["cal_rev"])
    c.write_last_pose(
        _path(s), list(lp.q), other, lp.seq + 1, lp.t
    )  # out of band: the file's turns are not the calibration's
    s.keeper.held, s.machine.hold_enable = (
        None,
        None,
    )  # (the file was changed out of band: judged afresh, at the next Enable)
    check_enable(s.machine)  # #1559: the no-reference hold is motion-only; the gate sets it and does not refuse Enable
    assert "no last_q" in (s.machine.hold_enable or "")
    rezero.rezero(s, before, [0])
    verify_zeros(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None and s.machine.hold_enable is None
    s.drive_power("enable")
    assert s.wait("on", 10.0)


def test_silence_restart_forgets_qok_and_reboot_recovers(emu):
    s = emu
    wait_booted(s)
    before = s.machine.status().q.copy()
    rezero.rezero(s, before, range(6))  # seeds the reference at the pose the legs stand at
    board_calibrated(s)
    s.clock.sleep(0.3)
    seq0, mtime0 = _last(s).seq, os.stat(_path(s)).st_mtime_ns
    for leg in range(6):  # a drive silent for >= 1 s
        s.emulator.command(f"fault {leg} mute")
    s.clock.sleep(1.5)
    assert s.machine.qok == 0  # the firmware forgot every angle a silent drive hid
    # refused: the silence faulted the machine and dropped the drives, which the one rule set (host/safety/powerrules.py) says before the
    # pose (no valid angles), with the way out: Release, then Enable (#953)
    with pytest.raises(ValueError, match=r"are disabled \(a fault dropped them\): Release, then Enable"):
        s.drive_power("enable")
    s.drive_power("release")  # taken at once over legs of unknown height (#678)
    assert s.waiting is None and _reboots(s) == []  # #2026: no drive answers, so no reboot is named and none is taken
    with pytest.raises(Refused, match="leg 2's drive does not answer") as e:
        s.drive_power("reboot", leg=2)
    assert e.value.code == "no_motor_power"
    for leg in range(6):  # the supply cut while silent: each 0x31 reads 0 where its shaft stands
        s.emulator.command(f"fault {leg} restart")
    for leg in range(6):
        s.emulator.command(f"fault {leg} mute off")
    s.clock.sleep(1.0)
    assert s.machine.qok == 0  # a restarted drive's 0x31 is not the crank: nothing re-learns it until a POWER reboot
    assert _last(s).seq == seq0 and os.stat(_path(s)).st_mtime_ns == mtime0  # nothing written off a silence
    assert _reboots(s) == [f"power reboot {leg}" for leg in range(6)]  # they answer
    for leg in range(6):  # each drive's power-up reads its own turn back
        s.drive_power("reboot", leg=leg)
    assert holds_within(lambda: s.machine.qok == ALL, 20.0, clock=s.clock, interval=0.02)
    s.clock.sleep(0.3)
    assert np.abs(s.machine.status().q - before).max() < math.radians(0.05)
    assert s.keeper.held is None


def test_mcu_reset_off_landing_flips_and_zero_apply_fixes(emu):
    """Bench 2026-11-28: leg 3 at +1.4 deg; the MCU reset's CONFIG window reads it a whole turn low (-21.1 deg). Enable is refused as
    continuity k=-1; a rezero(keep_fraction) commit (the zero apply) brings it back to +1.4 and writes the reference."""
    s = emu
    wait_booted(s)
    before = s.machine.status().q.copy()
    truth = before.copy()
    truth[3] = SEED_TRUTH_LEG3
    rezero.rezero(s, truth, [3])  # leg 3 reads +1.4 deg: the reference (in the calibration's frame)
    verify_zeros(s)
    s.clock.sleep(0.3)
    t0 = s.calib.turns[3]
    assert abs(_read(s)[3] - SEED_TRUTH_LEG3) < math.radians(0.05)
    s.emulator.command(
        "fault 3 turn -1"
    )  # the CONFIG window's whole-turn error, on the drive's count (the shaft stays)
    s.emulator.command("reboot 2")  # the MCU reset: the firmware boots from the host's CONFIG again
    assert s.wait("off", 30.0)
    s.clock.sleep(0.3)
    assert abs(_read(s)[3] - (SEED_TRUTH_LEG3 - TURN)) < math.radians(0.05)  # the flipped reading: a whole turn low
    check_enable(s.machine)  # #1559: the turn doubt is motion-only; the gate sets the hold and does not refuse Enable
    assert "continuity leg 3 k=-1" in (s.machine.hold_enable or "")
    assert s.keeper.held is not None
    assert s.keeper.doubted == (
        3,
    )  # the leg in doubt as data (#392): the frame carries it, so the page's "Let the IMU choose" needs no words
    blk = hostframe.block(
        s.host, s.machine.status(), s.machine.hold_enable, s.keeper.doubted, silence=hostframe.NO_SILENCE
    )
    assert blk["power"]["doubted"] == [3]
    rezero.rezero(s, truth, [3], keep_fraction=True)  # the one exit: the zero apply, a commit that seeds the reference
    verify_zeros(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None and s.machine.hold_enable is None and s.keeper.doubted == ()
    assert (
        s.calib.turns[3] == t0
    )  # the leg's own whole turn (the one it read before the flip): the G474 goes from its flipped turn back to it
    assert abs(_read(s)[3] - SEED_TRUTH_LEG3) < math.radians(0.05)
    assert abs(_last(s).q[3] - s.machine.status().q[3]) < math.radians(
        0.05
    )  # the file holds the angles the reads now have
    s.drive_power("enable")
    assert s.wait("on", 10.0)
    s.drive_power("stop")
    assert s.wait("stopped", 10.0)


def test_ambiguous_reference_holds_without_a_suggestion(emu):
    """A reference 0.4 turn from where leg 0 stands is held as ambiguous, with no whole-turn offer (classify's ambiguous band, owner side)."""
    s = emu
    wait_booted(s)
    st = s.machine.status()
    assert st.state in ("off", "stopped"), (
        st.state,
        st.fault,
    )  # (rezero's own rule; its refusal does not say why the machine is not)
    before = st.q.copy()
    rezero.rezero(s, before, range(6))
    verify_zeros(s)
    s.clock.sleep(0.3)
    lp = _last(s)
    off = [float(x) for x in lp.q]
    off[0] += 0.4 * TURN  # the file says leg 0 stood 0.4 turn away from where it stands now
    c.write_last_pose(_path(s), off, s.keeper.frame(), lp.seq + 1, lp.t)
    restart_keeper(
        s
    )  # (a file the keeper did not write is what a new session finds; a running one follows its own reads, #944)
    s.clock.sleep(0.3)
    # #1559: ambiguous is a turn doubt, motion-only: the gate sets the hold and does not refuse Enable
    check_enable(s.machine)
    assert "continuity leg 0 ambiguous" in (s.machine.hold_enable or "")
    assert "k=" not in (s.machine.hold_enable or "")
    rezero.rezero(s, before, range(6))  # the exit: a rezero commit seeds the reference again
    verify_zeros(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None


def test_a_rezero_transaction_seeds_the_reference_and_enable_runs(emu):
    """The re-zero transaction preserves the reads while it reseeds the continuity reference."""
    from dataclasses import replace

    s = emu
    wait_booted(s)
    assert s.keeper.held is not None and "no last_q" in s.keeper.held
    before = _read(s)
    s.calib = replace(s.calib, rev=0)  # (the real hub's flat file reads as rev 0: host/cal/calib.py load)
    rezero.rezero(s, before, range(6), keep_fraction=True)
    board_calibrated(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None and s.machine.hold_enable is None
    assert (
        np.abs(_read(s) - before).max() < 1e-3
    )  # the reads as they were (the whole turns move into the G474's counter: rezero's ORIGIN)
    s.drive_power("enable")
    assert s.wait("on", 10.0)
