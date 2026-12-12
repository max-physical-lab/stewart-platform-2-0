"""The lamp (host/machine/light.py): a level 0-1 as the wire's per mille, and the emulated G474 (the same C core as the board) answering through the whole path."""

import os

import pytest

from host.contract import verbs
from host.machine import fan, light
from host.machine.absent import AbsentMachine
from host.served.realsession import Session
from host.session import machsel
from tests.emufix import powered

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


def test_a_level_is_sent_as_its_duty_per_mille():
    assert [light.per_mille(x) for x in (0.0, 0.01, 0.5, 1.0)] == [0, 10, 500, 1000]
    for bad in (-0.1, 1.01):
        with pytest.raises(ValueError, match="0 <= level <= 1"):
            light.per_mille(bad)


def test_the_verb_rows_are_a_set_and_a_free_read_with_no_power_need():
    s, g = verbs.find({"type": "light", "action": "set"}), verbs.find({"type": "light", "action": "get"})
    assert s is not None and g is not None
    assert (s.lease, g.lease, s.power, g.power, s.drives, g.drives) == ("lease", "free", "any", "any", False, False)
    assert (s.args[0].name, s.args[0].lo, s.args[0].hi) == ("level", 0.0, 1.0)
    assert verbs.allowed(s, "real") is None and verbs.allowed(s, "emu") is None


@pytest.fixture(scope="module")
def emu():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}))
    yield s
    s.close()


def test_the_emulated_g474_answers_the_lamp_through_the_whole_path(emu):
    m = emu.machine
    assert light.get(m) == {"level": 0.0}
    assert light.set_level(m, 0.25) == {"level": 0.25}
    assert light.get(m) == {"level": 0.25}
    assert light.set_level(m, 0.0) == {"level": 0.0}


def test_a_hub_with_no_g474_refuses_the_lamp_and_the_fan_in_the_same_words():
    """The page showed `AttributeError: 'AbsentMachine' object has no attribute 'light'` (#766): every output a G474 carries is refused as no_device."""
    gone = AbsentMachine("no_board")
    for ask in (lambda: light.get(gone), lambda: light.set_level(gone, 0.5), lambda: fan.get(gone), lambda: fan.set_level(gone, 0.5)):
        with pytest.raises(ValueError, match="no_device"):
            ask()
