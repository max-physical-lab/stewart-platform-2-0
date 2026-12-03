"""The wiring check over the emulator's pty and the real link's code (host/served/realsession.py Session on `emu`): the same lines the sim gives
(tests/test_wiring.py), with the faults the emulator takes by its stdin (host/emu/emulator.py: `fault`, `ec`) and its `--addr` wiring."""

import pytest

from host.calrun import wiring as W
from host.session import machsel
from host.served.realsession import Session
from tests.emufix import SCALE


def _check(s):
    return W.check(s.machine, s.calib, s.clock.sleep)


@pytest.fixture(scope="module")
def sess():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu={"booted": True, "seed": 3})
    yield s
    s.close()


def test_a_healthy_emulated_wiring_passes_over_the_link(sess):
    lines = _check(sess)
    assert W.passed(lines), [(x["name"], x["value"]) for x in lines if not x["ok"]]


def test_a_silent_drive_on_the_emulator_is_named_by_id_leg_and_bus(sess):
    sess.emulator.command("fault 4 mute")  # leg 4: drive ID 5, FDCAN1 (IDs 4-6)
    bad = {x["name"]: x for x in _check(sess) if not x["ok"]}
    assert "ID 5 (leg 4)" in bad and "FDCAN1" in bad["ID 5 (leg 4)"]["wire"], sorted(bad)


def test_the_error_counters_of_the_emulator_reach_the_bus_line(sess):
    sess.emulator.command("ec 1 128 0")
    bad = {x["name"]: x for x in _check(sess) if not x["ok"]}
    assert any(n.startswith("FDCAN1 (") and n.endswith("errors") and bad[n]["value"] == "TEC 128 REC 0" for n in bad), sorted(bad)
