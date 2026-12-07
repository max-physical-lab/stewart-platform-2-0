"""The cooling fan (host/machine/fan.py): the level's window, the board's answer read (an old firmware and a silent one are refused in words), and
the emulated ESP32-C3 answering the same lines through the firmware's own AUX tunnel, with the verb's handler and its gate."""

import os

import pytest

from host.contract import verbs
from host.machine import fan
from host.served.realsession import Session
from host.session import machsel

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


def _said(*texts: str) -> list[dict]:
    return [{"t": 0.001 * i, "seq": i, "text": t} for i, t in enumerate(texts)]


def test_level_is_the_measured_window_and_zero_is_off():
    assert [fan.pm_of(x) for x in (0.0, 0.01, 0.5, 1.0)] == [0, 111, 145, 180]
    assert fan.level_of(0) == 0.0 and fan.level_of(110) == 0.0 and fan.level_of(180) == 1.0 and fan.level_of(145) == 0.5
    assert fan.level_of(300) is None and fan.level_of(50) is None  # (a duty the verb does not put it at)
    for lv in (0.05, 0.37, 0.9):
        assert fan.level_of(fan.pm_of(lv)) == pytest.approx(lv, abs=0.01)  # (a per-mille is 1/70 of the window)
    for bad in (-0.1, 1.01):
        with pytest.raises(ValueError, match="0 <= level <= 1"):
            fan.pm_of(bad)


def test_the_boards_answer_is_read_and_a_wrong_one_is_refused():
    got = fan.parse(_said("imu 1 2 3 4 5 6 7 0000001", "fan pm=145 duty=160 kick=1"))
    assert got == {"pm": 145, "duty": 0.145, "applied": 0.16, "kick": True, "level": 0.5, "line": "fan pm=145 duty=160 kick=1"}
    with pytest.raises(ValueError, match="no fan command"):
        fan.parse(_said("? fan 145"))  # (an ESP firmware from before the fan answers any line it does not know so)
    with pytest.raises(ValueError, match="<pm"):
        fan.parse(_said("? fan <pm 0-1000>"))
    with pytest.raises(ValueError, match="did not answer"):
        fan.parse(_said("pong 5"))
    with pytest.raises(ValueError, match="did not answer"):
        fan.parse([])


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
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False)
    yield s
    s.close()


def test_the_emulated_esp_answers_the_fan_through_the_whole_path(emu):
    """host/emu/espwire.py behind the firmware's AUX tunnel: off at the start, the start-up kick from off, the target after it, off again."""
    esp = emu.machine.esp
    assert fan.get(esp)["pm"] == 0 and fan.get(esp)["level"] == 0.0
    on = fan.set_level(esp, 0.5)  # 145 per mille is under the kick level: the board runs 160 for a second first
    assert (on["pm"], on["applied"], on["kick"], on["level"]) == (145, 0.16, True, 0.5)
    esp("imu 100", 1.1)  # (the board's clock is the plant's: lines closer than QUIET keep the listening to the wait, a second of emulated time)
    esp("imu 0", 0.1)
    after = fan.get(esp)
    assert (after["pm"], after["applied"], after["kick"]) == (145, 0.145, False)
    assert fan.set_level(esp, 1.0)["applied"] == 0.18  # (running: no kick)
    off = fan.set_level(esp, 0.0)
    assert (off["pm"], off["applied"], off["kick"]) == (0, 0.0, False)
    assert emu.machine.status().state in ("off", "stopped", "booting", "fault")  # (the fan changed nothing of the machine)
