"""The plate IMU's rotation alarm and its dismissal (#1830, #1831): a machine turned by hand trips the daemon's guard as a slipped crank does. Its
hold has its own code, refuses motion, and is lifted by `cal dismiss` with no calibration; every other hold is not. Mutants: every trip dismissible,
a dismissal after a relabel, with a leg unread now or since, in a safety stop or a turn wait, one that erases a trip that came meanwhile or another writer's hold, the doubt left in the file."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.served import sessionopen
from host.base.machines import QOK_ALL
from host.base.linkvocab import LinkError, Status
from host.cal import zerogate
from host.safety import boardstate, lastpose, powerrules
from host.safety import continuity as c
from host.safety.lastpose import ROTATION_ALARM, Keeper
from host.safety.powerrules import Ctx, View
from host.safety.powersteps import next_steps
from host.served import realhold
from host.session import machsel
from tests.emufix import SCALE, powered
from tests.livestub import resting_machine
from tests.manualclock import ManualClock
from tests.rtstub import sp2_daemon_binary
from tests.test_lastpose_keeper import crank_stub

ROOT = Path(__file__).resolve().parents[1]
TURNED = "the plate IMU's rotation disagrees with the encoders' by 5.02 deg over 0.5 s (> 5 deg): a crank slipped"
OTHER = "leg 3 read jumped a turn under drive"


def _keeper(tmp_path) -> tuple[Keeper, Any, str]:
    m = crank_stub(ManualClock())
    path = str(tmp_path / "last_pose.json")
    k = Keeper(m, path)
    c.seed_last_pose(path, m.q, k.frame(), 1, 0.0, qok=QOK_ALL)
    k.housekeep()  # (driven: the reads agree with the file, so they are followed from here)
    return k, m, path


def _doubt(k: Keeper, path: str) -> tuple[int, ...]:
    last = c.read_last_pose(path, k.frame())
    assert last is not None
    return tuple(last.doubt)


def test_a_dismissal_lets_the_machine_move_again_and_takes_the_reads_as_they_are(tmp_path):
    k, m, path = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    assert m.hold_enable == k.held and powerrules.held_code(m.hold_enable) == ROTATION_ALARM
    assert zerogate.hold_refusal(m) is not None
    k.housekeep()
    assert _doubt(k, path) == tuple(range(6))  # (a restart holds too, until a calibration)
    m.state, m.q = "stopped", [0.01] * 6  # the brake's settle, followed reads
    assert k.dismiss("page").startswith(ROTATION_ALARM)
    assert k.held is None and k.doubted == () and m.hold_enable is None and zerogate.hold_refusal(m) is None
    last = c.read_last_pose(path, k.frame())
    assert last is not None and last.doubt == () and last.q == pytest.approx(m.q)
    k.housekeep()
    assert _doubt(k, path) == (), "no mark was left to be written"
    k.check()
    assert k.held is None, "the next Enable finds the reads where the reference says"


def test_a_restart_says_the_rotation_alarm_again_with_its_time(tmp_path):
    """#2047: a restart says why and when the doubt began, the same after a second one. It is a doubt then, not a warning to dismiss: nobody
    followed the angles while no hub ran. An older file without the reason still opens, with the legs alone."""
    k, m, path = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    k.housekeep()
    last = c.read_last_pose(path, k.frame())
    assert last is not None and last.doubt_why and ROTATION_ALARM in last.doubt_why and last.doubt_t
    for legs in (tuple(range(6)), tuple(range(1, 6))):
        m.hold_enable = None  # (a fresh hub's machine carries no hold yet)
        fresh = Keeper(m, path)
        fresh.check()
        assert fresh.held is not None and fresh.held.startswith(f"turn_doubt: {ROTATION_ALARM}: {TURNED}"), fresh.held
        assert fresh.held.count("before a restart") == 1 and fresh.doubted == legs
        assert (kept := c.read_last_pose(path, k.frame())) and (kept.doubt_why, kept.doubt_t) == (
            last.doubt_why,
            last.doubt_t,
        )
        with pytest.raises(ValueError, match="not a warning that can be dismissed"):
            fresh.dismiss()
        # (a commit that settles one leg writes the file again; reconcile's at open comes before the first check)
        Keeper(m, path).seed(m.calib, None, proved=(0,))
    # (an older file: legs only, no reason kept)
    c.write_last_pose(path, last.q, last.frame, last.seq + 1, last.t, last.rest, doubt=(2,))
    old = c.read_last_pose(path, fresh.frame())
    assert old is not None and old.doubt == (2,) and old.doubt_why is None
    fresh2 = Keeper(m, path)
    m.hold_enable = None
    fresh2.check()
    assert fresh2.held == "turn_doubt: continuity leg 2 turn unknown, re-zero it", fresh2.held


def test_a_second_turn_is_a_new_warning_that_can_be_dismissed_too(tmp_path):
    k, m, _ = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    k.trip_driven(TURNED, rotation=True)  # enabled again with the warning standing, and turned again
    k.dismiss()
    k.trip_driven(TURNED, rotation=True)
    assert powerrules.held_code(m.hold_enable) == ROTATION_ALARM
    k.dismiss()
    assert m.hold_enable is None


@pytest.mark.parametrize(
    "trips", [(OTHER,), (OTHER, TURNED), (TURNED, OTHER)], ids=["other", "older doubt", "newer trip"]
)
def test_any_other_trip_still_needs_a_calibration(tmp_path, trips):
    k, m, _ = _keeper(tmp_path)
    for why in trips:
        k.trip_driven(why, rotation=why == TURNED)
    assert powerrules.held_code(m.hold_enable) == "turn_doubt"
    with pytest.raises(ValueError, match="not a warning"):
        k.dismiss()
    assert m.hold_enable is not None and k.held is not None


def _relabel(m):
    m.jumps += 1


def _unread(m):
    m.qok = 0b110111


def _no_link(m):
    m.lost = "silent 250 ms"


@pytest.mark.parametrize("lose", [_relabel, _unread, _no_link])
def test_a_position_lost_since_the_warning_is_not_dismissed_away(tmp_path, lose):
    k, m, path = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    k.housekeep()
    lose(m)
    with pytest.raises(ValueError, match="cal recalibrate"):
        k.dismiss()
    assert m.hold_enable is not None and _doubt(k, path) == tuple(range(6))


def test_a_trip_that_comes_during_the_dismissal_stands(tmp_path, monkeypatch):
    k, m, path = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    write = c.seed_last_pose

    def seed_then_trip(*a, **kw):
        write(*a, **kw)
        k.trip_driven(OTHER)

    monkeypatch.setattr(lastpose.c, "seed_last_pose", seed_then_trip)
    with pytest.raises(ValueError, match="changed meanwhile"):
        k.dismiss()
    assert powerrules.held_code(m.hold_enable) == "turn_doubt"
    assert _doubt(k, path) == tuple(range(6)), "marked at once: a restart now would hold too"


def test_a_relabel_during_the_dismissal_stands(tmp_path, monkeypatch):
    k, m, path = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    write = c.seed_last_pose

    def seed_then_relabel(*a, **kw):
        write(*a, **kw)
        m.jumps += 1

    monkeypatch.setattr(lastpose.c, "seed_last_pose", seed_then_relabel)
    with pytest.raises(ValueError, match="changed meanwhile"):
        k.dismiss()
    assert k.held is not None and _doubt(k, path) == tuple(range(6))


def test_a_second_rotation_trip_during_the_dismissal_stands_in_the_same_words(tmp_path, monkeypatch):
    k, m, _ = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    write = c.seed_last_pose

    def seed_then_turn(*a, **kw):
        write(*a, **kw)
        k.trip_driven(TURNED, rotation=True)

    monkeypatch.setattr(lastpose.c, "seed_last_pose", seed_then_turn)
    with pytest.raises(ValueError, match="changed meanwhile"):
        k.dismiss()
    assert powerrules.held_code(m.hold_enable) == ROTATION_ALARM


def _back(m, k):
    m.qok, m.lost = QOK_ALL, None


@pytest.mark.parametrize("lose", [_relabel, _unread, _no_link])
def test_a_leg_lost_and_read_again_is_a_doubt_from_then_on(tmp_path, lose):
    """A crank that moved unread comes back by an alias of its turn: that it reads again proves nothing."""
    k, m, _ = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    lose(m)
    k.housekeep()
    _back(m, k)
    k.housekeep()
    assert powerrules.held_code(m.hold_enable) == "turn_doubt" and k.doubted == tuple(range(6))
    with pytest.raises(ValueError, match="not a warning"):
        k.dismiss()


@pytest.mark.parametrize("a_pass", [True, False])
def test_a_wait_for_a_legs_turn_is_no_warning_to_wave_off(tmp_path, a_pass):
    k, m, path = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    k.paused = True
    if a_pass:
        k.housekeep()
    with pytest.raises(ValueError):
        k.dismiss()
    k.paused = False
    assert m.hold_enable is not None


def test_a_pass_in_a_turn_wait_makes_the_warning_a_doubt_for_good(tmp_path):
    k, m, _ = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    k.paused = True
    k.housekeep()
    k.paused = False
    assert powerrules.held_code(m.hold_enable) == "turn_doubt"


def _held_before(k):
    k.held = "turn_doubt: an earlier trip"


def _mark_unwritten(k):
    k.mark = (2,)


def _turn_wait(k):
    k.paused = True


@pytest.mark.parametrize("before", [_held_before, _mark_unwritten, _turn_wait])
def test_a_trip_on_top_of_an_open_doubt_is_a_doubt(tmp_path, before):
    k, m, _ = _keeper(tmp_path)
    before(k)
    k.trip_driven(TURNED, rotation=True)
    assert k.held is not None and powerrules.held_code(k.held) == "turn_doubt"


def test_a_trip_from_angles_not_followed_is_a_doubt(tmp_path):
    k, m, _ = _keeper(tmp_path)
    m.jumps += 1  # relabelled since the last pass
    k.trip_driven(TURNED, rotation=True)
    assert powerrules.held_code(m.hold_enable) == "turn_doubt"


def test_a_trip_under_another_writers_hold_is_a_doubt(tmp_path):
    k, m, _ = _keeper(tmp_path)
    m.hold_enable = "cal_pending: rezero 7 outcome unknown"
    k.trip_driven(TURNED, rotation=True)
    assert k.held is not None and powerrules.held_code(k.held) == "turn_doubt"
    assert m.hold_enable.startswith("cal_pending")


def test_a_safety_stop_or_old_reads_are_not_dismissed(tmp_path):
    k, m, path = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    k.housekeep()
    state, m.state = m.state, "fault"
    with pytest.raises(ValueError, match="clear the safety stop"):
        k.dismiss()
    m.state, m.rx = state, m.clock.now() - 5.0
    with pytest.raises(ValueError, match="not live"):
        k.dismiss()
    assert m.hold_enable is not None and _doubt(k, path) == tuple(range(6))
    m.rx = m.clock.now()
    k.dismiss()  # (nothing was lost: read again, it is the warning it was)
    assert m.hold_enable is None


def test_a_dismissal_that_cannot_be_recorded_leaves_the_warning(tmp_path, monkeypatch):
    k, m, _ = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)

    def full(*_a, **_kw):
        raise OSError("disk full")

    monkeypatch.setattr(lastpose.c, "seed_last_pose", full)
    with pytest.raises(ValueError, match="disk full"):
        k.dismiss()
    assert k.held is not None and m.hold_enable == k.held


def test_another_writers_hold_is_not_dismissed_with_it(tmp_path):
    k, m, _ = _keeper(tmp_path)
    k.trip_driven(TURNED, rotation=True)
    m.hold_enable = "cal_pending: rezero 7 outcome unknown"
    k.dismiss()
    assert k.held is None and m.hold_enable.startswith("cal_pending")


def test_nothing_to_dismiss_is_said(tmp_path):
    with pytest.raises(ValueError, match="no warning"):
        _keeper(tmp_path)[0].dismiss()


def test_every_hold_has_its_words_on_the_page_its_state_and_its_way_out():
    """One code, three readers: the board state and its next step (the CLI's), the page's words, and the hint a refusal carries."""
    for code in powerrules.HELD_HINTS:
        assert powerrules.held_code(f"{code}: why") == code
        assert code in powerrules.WORDS and code in boardstate.STATES


@pytest.mark.parametrize("state", ["off", "stopped", "on"])
def test_the_next_step_is_said_while_stopped_and_once_enabled(state):
    drives = (("off" if state == "off" else "on"),) * 6
    view = View(state, drives, held=f"{ROTATION_ALARM}: x")
    assert next_steps(view, Ctx("emu")) == ["cal dismiss"]
    camera = View(state, drives, held=f"{ROTATION_ALARM}: x", recal=())
    assert next_steps(camera, Ctx("real")) == ["cal recalibrate", "cal dismiss"]
    seen = View(state, drives, held=f"{ROTATION_ALARM}: x", recal=(), doubted=True, slipped=True)
    assert next_steps(seen, Ctx("real")) == ["cal recalibrate"], "the camera named the leg: the machine was not turned"
    unread = View(state, drives, held=f"{ROTATION_ALARM}: x", qok=0b110111)
    assert "cal dismiss" not in next_steps(unread, Ctx("emu")), "a leg is unread: the dismissal would be refused"


def test_a_machine_turned_by_hand_stops_warns_and_drives_again_after_the_dismissal(tmp_path, monkeypatch):
    """The whole path on sp2-daemon and the emulated G474 with its plate IMU: the drives stay on through the stop."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False, continuity=True
    )
    try:
        s.clock.sleep(3.0)
        assert s.keeper is not None
        s.keeper.seed(s.calib, None, proved=range(6))  # (as a served simulated machine's boot: its reads are the truth)
        s.drive_power("enable")
        assert s.wait_driving()
        end = s.clock.now() + 5.0
        while s.machine.stats["gyro_state"] != "watching" and s.clock.now() < end:
            s.clock.sleep(0.05)
        assert s.emulator is not None
        s.emulator.command("spin 25")
        assert s.wait("stopped", 10.0), (s.status().state, s.machine.stats)
        s.emulator.command("spin 0")
        assert set(s.machine.status().drives) == {"on"}
        held = s.machine.hold_enable
        assert held is not None and powerrules.held_code(held) == ROTATION_ALARM, held
        s.keeper.dismiss()
        s.clock.sleep(1.0)  # (the trip is latched until the next Enable: it is not a new one)
        assert s.machine.hold_enable is None
        s.drive_power("enable", patience=10.0)
        assert s.wait_driving()
        assert zerogate.hold_refusal(s.machine) is None and s.runner.tripped is None
    finally:
        s.close()


@pytest.mark.parametrize("drives, holds", [(("on",) * 6, True), (("off",) * 6, False), (("on",) * 5 + ("off",), False)])
def test_a_watchdogs_hold_says_whether_the_motors_hold(drives, holds):
    """A machine that lost its power in a run is told by the same message: the page must not say its motors are on."""
    machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), drives=drives))
    assert realhold.drives_on(SimpleNamespace(machine=machine)) is holds


def test_a_watchdogs_hold_with_no_link_claims_no_motors():
    def status():
        raise LinkError("no telemetry")

    assert realhold.drives_on(SimpleNamespace(machine=resting_machine(status=status))) is False


def test_the_page_words_every_hold_that_refuses_only_motion():
    """Every such hold has its alarm in the page's table (web/control/gate/boardstate.js BOARD), and this one alone can be dismissed there."""
    from host.machine.machine import MOTION_ONLY_HOLDS

    table = (ROOT / "web/control/gate/boardstate.js").read_text()
    rows = dict(re.findall(r"^  (\w+): row\((.*)\),$", table, re.M))
    assert all(rows[h].startswith("null, null, '") for h in MOTION_ONLY_HOLDS)
    assert [name for name, row in rows.items() if row.endswith("'dismiss'")] == [ROTATION_ALARM]
