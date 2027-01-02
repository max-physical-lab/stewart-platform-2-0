"""The motor supply's switch on the emulated machine, the same C core as the board's (firmware/g474/core/fw_run.c fw_supply): when the switch goes on the
G474 boots every drive again by itself, each leg on its own drive's answers, and the host sends nothing. The emulated drives power up as the real ones
(host/emu/world.py motor: silent for a start, then answering, then enabled where the shaft stands, each at its own time).

Bench 12-11: with the recovery split between the firmware and the host, a power-on left the machine in fault for ever (the drives came up enabled at
different times; a release was refused while a leg's boot had failed, a reboot while its drive was enabled: 4692 refused releases in one log), and the
emulator, whose drives came back at once and disabled, passed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from kin.crank import ZERO
from host.served import sessionopen
from host.base.machines import STEWART, const
from host.emu import world as emu_world
from host.emu.cmachine import CMachine
from host.emu.drivelink import Supply
from host.link import wire
from host.machine import motorsupply
from host.served.realpowerup import Powerup
from host.served.realsession import Session
from host.served.realtwin import Twin
from hwc.serve.machine.modes import Hold
from host.session.powerverb import restore_supply
from host.session import machsel, powerverb
from tests.emufix import SCALE
from tests.waiting import holds_within
from tests.realws import enable_at_rest
from tests.livestub import LeaseStub
from tests.livestub import live_stub, session_stub

UP_MAX = 3.5  # s after the switch-on by which every leg has its origin: a literal, not the firmware's own wait (#523: FW_UP_READY grown to 3.0 passed
# a bound derived from it). Bench 12-11: 3.12-3.23 s after the command (drives enabled to 1.04 s, FW_UP_READY 2.0 more, the boot); 3.5 leaves the margin

F5_STEP = 1.0  # motor rad: what a drive still powering up is told to move, and must not


def _run(m: CMachine, seconds: float, each=None) -> None:
    end = m.plant.t + seconds
    while m.plant.t < end:
        m.step()
        if each is not None:
            each()


def _frames(m: CMachine, since: int) -> dict[int, dict[int, int]]:
    """{drive address: {command byte: count}} of what the firmware sent from record index `since`."""
    out: dict[int, dict[int, int]] = {}
    for _, ident, code in list(m.world.sent)[since:]:
        out.setdefault(ident, {}).setdefault(code, 0)
        out[ident][code] += 1
    return out


def _waited_out(m: CMachine, since: int) -> bool:
    """Every drive's power-up is over (each in its power-up state: enabled, its count 0 where it stands) and the G474, still booting, has asked each
    0x3A and nothing else: nothing was written to a drive that its power-up's end would have undone."""
    early = _frames(m, since)
    asked_only = bool(early) and all(set(sent) == {0x3A} for sent in early.values())
    in_power_up_state = all(dv.enabled and dv.supply is Supply.READY for dv in m.world.p.drives)
    return asked_only and in_power_up_state and m.status().state == "booting" and m.qok == 0


@pytest.fixture
def machine():
    """One machine per test (#523): a failure in one test is that test's own, not a cascade through the next ones' state."""
    m = CMachine(
        None, seed=1
    )  # (booted on at pose 0: its own supply switched on through the same path, cmachine._supply_on)
    m.boot()
    _run(m, 0.3)  # (settled: every leg's position read answered afresh, as a running machine's are; at the boot's
    # last instant a leg still arming can be past the release gate's freshness window, fw_power.c at_rest)
    return m


def _cycled(m: CMachine) -> int:
    """The machine released, its supply switched off for the dwell and on again, no time run after it. Returns the frames the firmware had sent by then."""
    m.power("release")
    _run(m, 0.4)
    n = len(m.world.sent)
    m.motor_power(wire.MPWR_OFF)
    _run(m, motorsupply.DWELL_S + 0.05)
    m.motor_power(wire.MPWR_ON)
    return n


def test_off_asks_no_drive_anything_and_on_boots_every_leg_with_no_host_command(machine):
    m = machine
    m.power("release")
    _run(m, 0.4)
    assert m.status().state == "off"
    n = len(m.world.sent)
    m.motor_power(wire.MPWR_OFF)
    _run(m, motorsupply.DWELL_S + 0.05)
    st = m.status()
    assert st.state == "fault" and "motor power off" in (st.fault or "") and m.qok == 0
    assert len(m.world.sent) == n  # not one frame to a drive whose supply is off: no read, no heartbeat
    assert all(dv.supply is Supply.DARK and not dv.enabled for dv in m.world.p.drives)
    m.motor_power(wire.MPWR_ON)
    assert (
        m.status().state == "booting" and m.status().fault is None
    )  # at once: the G474's own boot, not a fault the host must recover from
    t_on, states = m.plant.t, []
    enabled_at: dict[int, float] = {}

    def watch():
        states.append(m.app.state)
        for i, dv in enumerate(m.world.p.drives):
            if i not in enabled_at and dv.enabled:
                enabled_at[i] = m.plant.t - t_on

    _run(m, emu_world.UP_END_RANGE[1] + 0.05, watch)
    assert _waited_out(m, n), (m.status(), _frames(m, n))
    _run(m, UP_MAX - emu_world.UP_END_RANGE[1] + 0.3, watch)
    st = m.status()
    assert st.state == "off" and st.fault is None and m.qok == 0b111111 and all(d == "off" for d in st.drives)
    assert set(states) == {"booting", "off"}  # one boot: no fault on the way, whatever order the drives came up in
    assert (
        sorted(enabled_at) == list(range(6)) and len({round(t, 3) for t in enabled_at.values()}) > 1
    )  # every drive powered up enabled, each at its own time
    assert not any(
        dv.enabled for dv in m.world.p.drives
    )  # and the G474 disabled each (it holds none: nothing was adopted)
    for ident, sent in _frames(m, n).items():
        assert sent.get(0xF3) == 1 and sent.get(0x92) == 1, (ident, sent)  # disabled once, its origin taken once
        assert 0xF5 not in sent and 0xF7 not in sent, (ident, sent)  # never moved, never held
    assert np.abs(np.array(st.q) - m.truth()).max() < np.radians(
        0.2
    )  # the angles are the cranks' (the whole turn nearest the one each had)


def test_the_origins_of_a_power_up_stand_and_the_machine_enables(machine):
    """The bench of 12-11: a drive booted before its power-up ended lost its origin 1.4 s later (its count went from its raw angle to 0 under it)."""
    m = machine
    _cycled(m)
    _run(
        m, UP_MAX + 0.1
    )  # (its own power-up; the origins must be there by UP_MAX and then stand while the drives' power-ups end)
    assert m.status().state == "off" and m.qok == 0b111111
    _run(m, 3.0)
    st = m.status()
    assert st.state == "off" and st.fault is None and m.qok == 0b111111  # no drive's count moved under its origin
    assert np.abs(np.array(st.q) - m.truth()).max() < np.radians(0.2)
    m.power("enable")
    _run(m, const("PROVE_T") + 1.0)  # (the check stroke of the Enable: #341)
    assert m.status().state == "on"


def test_an_off_under_enabled_drives_is_taken_and_the_next_on_boots_them(machine):
    m = machine
    assert m.status().state == "on"
    before = m.truth()
    m.motor_power(wire.MPWR_OFF)  # the strongest stop: taken in every state
    _run(m, motorsupply.DWELL_S + 0.05)
    st = m.status()
    assert st.state == "fault" and "motor power off" in (st.fault or "") and all(d == "off" for d in st.drives)
    with pytest.raises(ValueError, match="the motor supply is off"):
        m.power("release")  # nothing to release, nobody to ask: the switch is the way back
    m.motor_power(wire.MPWR_ON)
    _run(m, UP_MAX + 0.6)
    st = m.status()
    assert st.state == "off" and st.fault is None and m.qok == 0b111111
    assert np.abs(np.array(st.q) - m.truth()).max() < np.radians(0.2) and np.abs(m.truth() - before).max() < np.radians(
        1.0
    )  # (the gearboxes held it)


def test_an_off_in_the_middle_of_the_power_up_ends_it(machine):
    m = machine
    m.power("release")
    _run(m, 0.4)
    assert m.status().state == "off"
    m.motor_power(wire.MPWR_OFF)
    _run(m, motorsupply.DWELL_S + 0.05)
    m.motor_power(wire.MPWR_ON)
    _run(m, emu_world.UP_ANSWER[0] / 2)  # (no drive answers yet)
    m.motor_power(wire.MPWR_OFF)
    n = len(m.world.sent)
    _run(
        m, emu_world.UP_END_RANGE[1] + 0.3
    )  # (past every time of the power-ups that were under way; inside the off-dwell)
    assert len(m.world.sent) == n and m.status().state == "fault"  # the G474 asks nothing more
    assert all(
        dv.supply is Supply.DARK and not dv.enabled for dv in m.world.p.drives
    )  # and no drive finished a power-up whose supply was cut
    with pytest.raises(ValueError, match="refused"):
        m.motor_power(wire.MPWR_ON)  # (inside the off-dwell)
    _run(m, motorsupply.DWELL_S)
    m.motor_power(wire.MPWR_ON)
    _run(m, UP_MAX + 0.6)
    assert m.status().state == "off" and m.qok == 0b111111


def test_an_off_after_a_drive_said_enabled_and_before_its_power_up_ended_is_recovered_by_the_next_on(machine):
    """#523: the supply cut when some drive has already said enabled (its power-up still runs), then on again: nothing is left half done, the
    second power-up boots every leg as the first would have."""
    m = machine
    _cycled(m)
    n = len(m.world.sent)
    _run(m, emu_world.UP_ENABLE[1] + 0.05)
    assert any(
        dv.enabled and dv.supply is Supply.STARTING for dv in m.world.p.drives
    )  # (a drive said enabled; its power-up has not ended)
    m.motor_power(wire.MPWR_OFF)
    _run(m, motorsupply.DWELL_S + 0.05)
    st = m.status()
    assert st.state == "fault" and "motor power off" in (st.fault or "")
    assert all(
        dv.supply is Supply.DARK and not dv.enabled for dv in m.world.p.drives
    )  # (no drive finished a power-up whose supply was cut)
    for ident, sent in _frames(m, n).items():
        assert not ({0xF5, 0xF7} & set(sent)), (ident, sent)  # (nothing written that moves or holds a drive)
    m.motor_power(wire.MPWR_ON)
    _run(m, UP_MAX + 0.1)
    st = m.status()
    assert st.state == "off" and st.fault is None and m.qok == 0b111111 and all(d == "off" for d in st.drives)
    assert not any(dv.enabled for dv in m.world.p.drives)


def test_a_drive_with_no_supply_takes_no_enable_zero_or_hold_and_the_power_up_gap_is_the_benchs(machine):
    """#522: a drive whose supply is off (or not up yet) cannot be enabled, zeroed or held by the frames it is sent, and each power-up ends 1.44-1.46 s
    after the drive says enabled (bench 12-11: 1.46 s at most), whatever the draws of the two times."""
    m = machine
    _cycled(m)  # (the supply cut and on again: every drive is silent and unsupplied until it answers)
    assert all(dv.supply is Supply.DARK for dv in m.world.p.drives)
    t = m.plant.t
    for dv in m.world.p.drives:
        dv.f3(t, True)
        dv.zero(t)
        dv.f7(t)
    enabled_at: dict[int, float] = {}
    ready_at: dict[int, float] = {}
    t_on = m.plant.t

    def watch():
        for i, dv in enumerate(m.world.p.drives):
            if i not in enabled_at and dv.enabled and dv.supply is Supply.STARTING:
                enabled_at[i] = m.plant.t - t_on
            if i in enabled_at and i not in ready_at and dv.supply is Supply.READY:
                ready_at[i] = m.plant.t - t_on

    _run(m, 0.05, watch)
    assert all(
        dv.supply is Supply.DARK and not dv.enabled for dv in m.world.p.drives
    )  # (the frames sent to the dark drives changed nothing; none answers yet)
    _run(m, emu_world.UP_END_RANGE[1] + 0.1, watch)
    assert all(dv.supply is Supply.READY for dv in m.world.p.drives)  # (each drive that answered has its supply)
    assert sorted(ready_at) == list(range(6))
    for i in range(6):
        gap = ready_at[i] - enabled_at[i]
        assert emu_world.UP_GAP[0] - 0.01 <= gap <= emu_world.UP_GAP[1] + 0.01, (i, gap)


def test_a_drive_still_powering_up_answers_and_keeps_nothing_it_is_sent(machine):
    """#522: between a drive's first answer and its power-up's end nothing written to it stands (drivelink.py TAKES: a 0x92 and an F3 0 measured on the
    bench 12-11; the settings and the F5 assumed, the strict side), though it answers. A firmware that wrote early would run on settings it has not got."""
    m = machine
    w = m.world
    _cycled(m)
    _run(m, emu_world.UP_ENABLE[1] + 0.1)
    dv = w.p.drives[0]
    assert dv.supply is Supply.STARTING and dv.enabled
    regs, stall, stood, answered = dict(w.regs[0]), dv.stall_config(), dv.theta, []
    t = m.plant.t
    w.at_drive(0, bytes([0x83, 0x01, 0x23, 0]))(t)
    dv.zero(t)
    dv.set_stall(t, stall[0] + 1.0, stall[1] + 1.0, answered.append)
    dv.f5(t, dv.read_pos() + F5_STEP, 300, 0)
    _run(m, 0.1)  # (a taken F5 is there by then: 1 rad at 300 RPM is 32 ms)
    assert (
        len(answered) == 1 and abs(dv.theta - stood) < F5_STEP / 20
    )  # (it answered the write; enabled, it did not go where the F5 said)
    dv.f3(m.plant.t, False)
    _run(m, 0.05)
    assert not dv.enabled  # (the F3 0 reads back 0, as on the bench)
    _run(m, emu_world.UP_END_RANGE[1] - emu_world.UP_ENABLE[1])
    assert dv.supply is Supply.READY and dv.enabled  # (the F3 0 undone)
    assert w.regs[0] == regs and dv.stall_config() == stall and dv.silence == 0.0
    assert abs(dv.read_pos()) < F5_STEP / 20  # (its count 0 where it stands)


def test_a_dark_drive_on_a_bus_another_drive_acknowledges_keeps_no_setting(machine):
    """#522: one powered drive acknowledges for the whole bus, so a frame to its dark neighbour is off the G474's hands and changes nothing there."""
    w = machine.world
    w.p.drives[1].cut()
    regs, writes = dict(w.regs[1]), w.writes[1]
    w.at_drive(1, bytes([0x83, 0x01, 0x23, 0]))(machine.plant.t)
    assert w.regs[1] == regs and w.writes[1] == writes


# ---- over the real link's code: the emulator process, a Session and the hub's power-up companion ----
@pytest.fixture
def waiting_session(fresh_session):
    assert fresh_session.supply is not None
    fresh_session.supply.ask("off")  # (these tests switch it themselves)
    return fresh_session


@pytest.fixture
def fresh_session(tmp_path, monkeypatch):
    """An emulated machine as the SIM hub finds it after a deploy: its switch off, nothing asked of it yet."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    twin = Twin("golf")
    s = sessionopen.open_session(
        machsel.parse("emu"),
        scale=SCALE,
        emu={
            "plant": "crude",
            "seed": 3,
            "unpowered": True,
        },  # (the bench as it starts: the G474 up, its motor supply's switch off)
        prepare=False,
        twin=twin,
        unpowered_ok=True,
        ready_timeout=2.0,
        continuity=True,
        boot_truth=True,
    )
    yield s
    s.close()
    twin.close()


def _switch_on(s: Session) -> None:
    """`power motor on` as the verb sends it (host/session/powerverb.py motor: one MPWR), once the G474's off-dwell has passed."""
    end = s.clock.now() + 4 * motorsupply.DWELL_S
    while True:
        try:
            s.machine.motor_power(wire.MPWR_ON)
            return
        except ValueError as e:
            if "refused" not in str(e) or s.clock.now() > end:
                raise
            s.clock.sleep(0.2)


def test_power_motor_on_makes_a_waiting_session_drivable_and_the_host_sends_no_power_command(waiting_session):
    s = waiting_session
    assert s.waiting is not None and s.waiting.legs == list(range(6)) and s.machine.lost is None
    sent: list[tuple[str, int | None]] = []
    real_power = s.machine.power

    def power(action, leg=None):
        sent.append((action, leg))
        return real_power(action, leg)

    s.machine.power = power
    p = Powerup(cast(Any, SimpleNamespace(snapshot=lambda: (s, None), vision=None)))
    p.start()
    try:
        _switch_on(s)
        assert holds_within(lambda: s.waiting is None, 60), (s.waiting, s.machine.status())
        st = s.machine.status()
        assert st.state == "off" and st.fault is None and np.isfinite(st.q).all() and all(d == "off" for d in st.drives)
        assert sent == []  # the G474 booted its drives: no release, no reboot, no stop from the host
        # the same from a session that was ready (its drives had read): off, then on, and it is drivable again with nothing else asked
        s.machine.motor_power(wire.MPWR_OFF)
        assert s.wait("fault", 30), s.machine.status()
        assert holds_within(lambda: not np.isfinite(s.machine.status().q).any(), 30)
        _switch_on(s)
        assert s.wait("off", 30), s.machine.status()
        # the Enable is refused by the host's pose (powerview: pose_lost=host.lost, decided by the host's tick), not by the machine's
        # reads alone: wait for both (#1302, job 26456 was refused at enable_at_rest with the machine's q already finite)
        assert holds_within(lambda: s.host.lost is None and bool(np.isfinite(s.machine.status().q).all()), 30), (
            s.host.lost,
            s.machine.status(),
        )
        assert sent == []
        enable_at_rest(s)
        assert s.wait("on", 30), s.machine.status()
    finally:
        p.stop()


def _verb(s: Session, state: str) -> None:
    """`power motor <state>`, the verb a client sends (it records what was asked)."""
    live = live_stub(session=s, hold=lambda: None, lease=LeaseStub(holder=None))
    powerverb.motor(cast(Any, live), {"type": "power", "action": "motor", "state": state})


def _supply(s: Session) -> str | None:
    return s.machine.motor_supply()


def test_an_emulated_machine_nobody_asked_anything_of_is_fed_by_the_hub_and_a_deliberate_off_stays(fresh_session):
    """SIM 12-14: each deploy left the machine dark (a new emulator, its record emptied) until a person pressed Motor on."""
    s = fresh_session
    assert s.waiting is not None and _supply(s) == "off"
    p = Powerup(cast(Any, SimpleNamespace(snapshot=lambda: (s, None), vision=None)))
    p.start()
    try:
        assert holds_within(lambda: s.waiting is None, 60), (s.waiting, s.machine.status())
        assert _supply(s) == "on" and s.machine.status().state == "off" and np.isfinite(s.machine.status().q).all()
        _verb(s, "off")
        assert holds_within(lambda: _supply(s) == "off", 10)
        assert s.drive_power("release") is None  # (done already: not refused)
        assert not holds_within(lambda: _supply(s) == "on", 2 * motorsupply.DWELL_S, clock=s.clock)
    finally:
        p.stop()


def test_a_g474_reset_under_a_supply_asked_on_is_fed_again_and_one_asked_off_stays_off(waiting_session):
    """#912: every G474 reset leaves the switch off, and only `power motor on` sent MPWR ON, so a reset (a watchdog, a crash) left the drives dark
    until a person noticed."""
    s = waiting_session
    p = Powerup(cast(Any, SimpleNamespace(snapshot=lambda: (s, None), vision=None)))
    p.start()
    try:
        s.clock.sleep(motorsupply.DWELL_S)  # (the boot's off-dwell)
        _verb(s, "on")
        assert holds_within(lambda: s.waiting is None, 60), (s.waiting, s.machine.status())
        s.emulator.command("reboot 2")
        assert holds_within(lambda: _supply(s) == "off", 10), "the reset did not open the switch"
        assert holds_within(lambda: _supply(s) == "on", 10 * SCALE + 2 * motorsupply.DWELL_S, clock=s.clock), (
            "the supply asked on was not restored"
        )
        assert s.wait("off", 30), s.machine.status()
        assert holds_within(lambda: bool(np.isfinite(s.machine.status().q).all()), 30)
        _verb(s, "off")
        assert holds_within(lambda: _supply(s) == "off", 10)
        s.emulator.command("reboot 2")
        assert not holds_within(lambda: _supply(s) == "on", 2 * motorsupply.DWELL_S, clock=s.clock), (
            "a supply asked off came back on"
        )
    finally:
        p.stop()


# ---- #594: the emulator's `--powered` start is the switch closed at boot, not a machine past the switch ----
def test_a_powered_emulator_is_fed_at_once_and_its_motor_off_darkens_the_drives_and_on_feeds_them_again():
    from host.emu import board as emu_board

    b = emu_board.build(seed=3, plant="crude", powered=True)
    w, app = b.world, b.app
    assert all(
        dv.supply is Supply.READY and not dv.mute for dv in w.p.drives
    )  # (fed and answering at once: no 2.5 s power-up to wait out)
    t = w.p.t
    emu_board.run_to(b, t + 0.1)
    assert app.status(0.0)["fault"] is None or "motor power off" not in str(
        app.status(0.0)["fault"]
    )  # the core reads its switch as ON
    app.rx(w.p.t, wire.encode(wire.MpwrCmd(1, wire.MPWR_OFF), STEWART))
    w.emit()
    emu_board.run_to(b, w.p.t + 0.3)
    assert all(
        dv.supply is Supply.DARK for dv in w.p.drives
    )  # `power motor off` is no longer a no-op: the drives are dark
    assert "motor power off" in str(app.status(0.0)["fault"])
    emu_board.run_to(b, w.p.t + motorsupply.DWELL_S + 0.05)
    app.rx(w.p.t, wire.encode(wire.MpwrCmd(2, wire.MPWR_ON), STEWART))
    w.emit()
    emu_board.run_to(b, w.p.t + emu_world.UP_END_RANGE[1] + 0.2)
    assert all(dv.supply is Supply.READY for dv in w.p.drives)


def test_frames_no_powered_drive_acknowledges_are_retransmitted_then_cancelled(machine):
    """#522: for the first 0.79 s after the switch goes on no drive acknowledges (bench 12-11), so the G474's frames stay in its FIFO: the port
    cancels them after 20 ms, the error counter stands at error-passive, and none reaches a drive. Once the drives answer, the counter falls
    back to 0 and the power-up goes on."""
    m = machine
    w = m.world
    _cycled(m)
    n, seen = len(m.world.sent), len(w.log)
    _run(m, emu_world.UP_ANSWER[0] - 0.05)
    assert len(m.world.sent) > n  # the core asks
    assert not [r for r in list(w.log)[seen:] if r[2] == "request"]  # and nobody hears it
    assert w.tec == [emu_world.TEC_PASSIVE] * 2
    _run(m, emu_world.UP_END_RANGE[1] + 1.0)
    assert w.tec == [0, 0] and not any(w.stuck)
    assert m.status().state == "off" and m.qok == 63


@pytest.mark.parametrize(
    ("driving", "asked"),
    [(Hold(ZERO, label="move"), [wire.MPWR_ON]), (object(), [])],
    ids=["a finished move's hold", "driving"],
)
def test_the_supply_is_restored_while_the_host_only_holds_whatever_the_mode_is_called(driving, asked):
    """#1086: a finished move's hold keeps the label `move`, and that name alone kept a supply asked on from coming back."""
    sent: list[int] = []
    machine = SimpleNamespace(lost=None, motor_supply=lambda: "off", motor_power=sent.append)
    session = session_stub(
        supply=SimpleNamespace(due=lambda supply, now: True, note=lambda why, wall: None),
        machine=machine,
        mode="move",
        host=SimpleNamespace(mode=driving),
        status=lambda: SimpleNamespace(drives=("off",) * 6),
    )
    restore_supply(session)
    assert sent == asked
