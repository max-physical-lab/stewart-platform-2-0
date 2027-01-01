"""#1278: a dark-started emulator's motor supply is restored by the hub alone, and every leg then reads.

The emulator starts with its supply OFF on purpose (host/emu/process.py: the bench starts dark, #511/#512). The hub's power-up companion
(host/served/realpowerup.py) must then switch the supply ON by itself: `restore_supply` (host/session/powerverb.py) sends MPWR ON once the
supply has read off for the G474's dwell and `on` is wanted (no record: wanted). The SIM hub sat dark for hours because that path never sent
it. This test is the companion's look and nothing else: no `motor_power` call, no `power enable`. It must see the supply on and every leg
reading within a bounded time; when it does not, the failure names why the restore said no (the supply record's `why`)."""

import time

import pytest

from host.served import sessionopen
from host.session import powerverb
from host.rules.opening import Opening
from host.session import machsel
from tests.emufix import SCALE, dark_start

DEADLINE_S = 90.0  # wall s: a dark start restored by the look is a few link seconds


def _open_dark(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    with dark_start():
        s = sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE))
    assert s.waiting is not None
    return s


def _look(s) -> bool:
    """The companion's look (host/served/realpowerup.py look): restore the supply if owed, then the wait's step. True when every leg reads."""
    powerverb.restore_supply(s)
    if s.waiting is None:
        s.await_turns()
        return False
    return s.power_step()


def test_a_dark_emulator_is_powered_by_the_look_and_every_leg_reads(tmp_path, monkeypatch):
    s = _open_dark(tmp_path, monkeypatch)
    try:
        s.clock.sleep(2.0)
        assert s.machine.motor_supply() == "off", "the emulator must start dark: the test is about the restore"
        assert s.supply is not None and s.supply.want == "on", "no record means on: the hub must switch it on by itself"
        deadline = time.monotonic() + DEADLINE_S
        ready = False
        while not ready and time.monotonic() < deadline:
            ready = _look(s)
            if not ready:
                s.clock.sleep(0.5)
        assert ready, (
            f"not every leg read within {DEADLINE_S:.0f} s: supply={s.machine.motor_supply()!r}, "
            f"restore said no because: {getattr(s.supply, 'why', None)!r}, waiting={s.waiting}"
        )
        assert s.machine.motor_supply() == "on"
        s.clock.sleep(2.0)
        assert s.waiting is None
        assert s.status().fault is None, s.status().fault
    finally:
        s.close()


@pytest.mark.parametrize("gap_s", [0.0, 5.0])
def test_the_look_keeps_trying_until_the_dwell_has_passed_then_restores(tmp_path, monkeypatch, gap_s):
    """A look made during the dwell says so, and the next one after it sends ON: the dwell is counted in the link's seconds, and a look that
    comes back early must not restart it (the dwell resets whenever the switch reads other than off)."""
    s = _open_dark(tmp_path, monkeypatch)
    try:
        s.clock.sleep(gap_s)
        powerverb.restore_supply(s)  # a look during the dwell (or right at the start): nothing is owed yet
        deadline = time.monotonic() + DEADLINE_S
        while s.machine.motor_supply() != "on" and time.monotonic() < deadline:
            powerverb.restore_supply(s)
            s.clock.sleep(0.5)
        assert s.machine.motor_supply() == "on", f"not restored: {getattr(s.supply, 'why', None)!r}"
    finally:
        s.close()
