"""The cooling fan (host/machine/fan.py): the page's level as the wire's per mille, the board's answer read as the page reads it (a firmware without the fan and a silent
one refused in words), and the emulated G474 (the same C core as the board: the window and the start-up kick are its) answering through the whole path with the verb's rows."""

import os
import time
from typing import cast

import pytest

from host.contract import verbs
from host.link import wire
from host.link.linkcore import LinkCore
from host.link.linkio import LinkError
from host.machine import fan
from host.served.realsession import Session
from host.session import machsel
from tests.emufix import powered

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


def test_level_is_sent_per_mille_of_the_window_and_the_window_is_the_firmwares():
    assert [fan.per_mille(x) for x in (0.0, 0.01, 0.5, 0.95, 1.0)] == [0, 10, 500, 950, 1000]
    assert wire.FAN_LEVEL_MAX == 1000  # (fw_cfg.h FW_FAN_LEVEL_MAX: the host reads it, never copies it; the duty the level is, is the board's answer)
    for bad in (-0.1, 1.01):
        with pytest.raises(ValueError, match="0 <= level <= 1"):
            fan.per_mille(bad)


def test_the_boards_state_is_read_as_the_page_reads_it():
    got = fan.state(wire.FanState(500, 145, 160, True, 7))
    assert got == {"level": 0.5, "pm": 145, "duty": 0.145, "applied": 0.16, "kick": True}
    assert fan.state(wire.FanState(0, 0, 0, False))["level"] == 0.0


class _Link:
    """The slice of LinkCore `fan.ask` uses: a G474 that never answers, with HEALTH frames that do or do not carry the fan."""

    def __init__(self, health_fan):
        z = (0,) * 6
        self.seq, self.written, self._health = 0, [], [(0.0, wire.HealthMsg(1, 0, 0, 0, 0, 0, (0, 0), (0, 0), z, z, z, z, z, fan=health_fan))]

    def _next(self):
        self.seq += 1
        return self.seq

    def _mark_waiting(self, seq):
        pass

    def _unmark_waiting(self, seq):
        pass

    def write(self, msg):
        self.written.append(msg)

    def _await_answer(self, seq):
        raise LinkError(f"no reply to command {seq}")

    def health(self):
        return self._health


def test_a_firmware_without_the_fan_and_a_silent_one_are_refused_in_words():
    old = _Link(None)  # (a HEALTH of the layout before the fan's tail: the capability is absent)
    with pytest.raises(ValueError, match="no fan command"):
        fan.ask(cast(LinkCore, old), 500)
    assert old.written == [wire.FanCmd(1, 500)]
    with pytest.raises(ValueError, match="did not answer"):
        fan.ask(cast(LinkCore, _Link(wire.FanState(0, 0, 0, False))), wire.FAN_QUERY)  # (it has the fan, and is not answering)


def test_the_verb_rows_are_a_set_and_a_free_read_with_no_power_need():
    s, g = verbs.find({"type": "fan", "action": "set"}), verbs.find({"type": "fan", "action": "get"})
    assert s is not None and g is not None
    assert (s.lease, g.lease, s.power, g.power, s.drives, g.drives) == (
        "lease",
        "free",
        "any",
        "any",
        False,
        False,
    )  # (no safety device: not a stop, no drive, any state)
    assert (s.args[0].name, s.args[0].lo, s.args[0].hi) == ("level", 0.0, 1.0)
    assert verbs.allowed(s, "real") is None and verbs.allowed(s, "emu") is None  # (the same on the simulated machine and the real one)


@pytest.fixture(scope="module")
def emu():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}))
    yield s
    s.close()


def test_the_emulated_g474_answers_the_fan_through_the_whole_path(emu):
    """The C core behind the real wire: off at the start, the start-up kick from off, the target after it, off again, a level the wire refuses (the firmware refuses the same in C: ut_fan.c) that changes nothing."""
    m = emu.machine
    assert fan.get(m) == {"level": 0.0, "pm": 0, "duty": 0.0, "applied": 0.0, "kick": False}
    on = fan.set_level(m, 0.5)  # 145 per mille is under the kick level: the board runs 160 for a second first
    assert (on["pm"], on["applied"], on["kick"], on["level"]) == (145, 0.16, True, 0.5)
    deadline = time.monotonic() + 30
    while fan.get(m)["kick"] and time.monotonic() < deadline:  # (the board's clock is the plant's: a second of emulated time, ~4 s at the default scale)
        time.sleep(0.1)
    after = fan.get(m)
    assert (after["pm"], after["applied"], after["kick"]) == (145, 0.145, False)
    assert fan.set_level(m, 1.0)["applied"] == 0.18  # (running: no kick)
    with pytest.raises(ValueError, match="fan level 1001"):
        m.fan(1001)
    assert fan.get(m)["pm"] == 180  # (a refused level changed nothing)
    off = fan.set_level(m, 0.0)
    assert (off["pm"], off["applied"], off["kick"]) == (0, 0.0, False)
    deadline = time.monotonic() + 30
    while (
        not ((h := m.health()) and h[-1][1].fan is not None and h[-1][1].fan.level == 0) and time.monotonic() < deadline
    ):  # (HEALTH comes at 10 Hz of emulated time)
        time.sleep(0.1)
    assert m.health()[-1][1].fan == wire.FanState(0, 0, 0, False)  # HEALTH's fan tail: the capability, and the same state
    assert m.status().state in ("off", "stopped", "booting", "fault")  # (the fan changed nothing of the machine)
