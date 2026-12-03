"""The wiring check (host/calrun/wiring.py, `cal wiring`) on the simulated machine (CMachine): a healthy wiring passes, and each wiring fault
fails with the line that names its bus and drive ID. The emulator's run through the real link is tests/test_wiring_emu.py. No motion is
commanded, and nothing is written: the calibration file is the same bytes after the check."""

import json

import pytest

from host.calrun import wiring as W
from host.emu.cmachine import CMachine
from host.link.fwcfg import drive_can_buses


def _run(m, **kw):
    def wait(dt):
        t = m.plant.t + dt
        while m.plant.t < t:
            m.step()

    return W.check(m, m.calib, wait, **kw)


def _failing(lines):
    return [x for x in lines if not x["ok"]]


@pytest.fixture(scope="module")
def healthy():
    m = CMachine(None, booted=True)
    m.boot()
    return _run(m)


def test_the_bus_names_come_from_board_h():
    assert drive_can_buses() == (("FDCAN2", "PB5", "PB6"), ("FDCAN1", "PD0", "PD1"))  # firmware/g474/include/board.h, bus 0 first


def test_a_healthy_wiring_passes_and_says_what_it_could_not_see(healthy):
    assert W.passed(healthy), _failing(healthy)
    assert any(x["warn"] and x["name"] == "rest pose vs landing" for x in healthy)  # the swap the check cannot see is said, not passed silently
    assert sum(x["name"].startswith("ID ") for x in healthy) == 6


def test_a_silent_drive_fails_its_line_with_its_id_leg_and_bus():
    m = CMachine(None, booted=True)
    m.boot()
    m.world.fault(4, "mute")  # leg 4 = drive ID 5, on FDCAN1 (IDs 4-6)
    bad = _failing(_run(m))
    names = {x["name"]: x for x in bad}
    assert "ID 5 (leg 4)" in names, [x["name"] for x in bad]
    assert "silent" in names["ID 5 (leg 4)"]["value"] and "FDCAN1" in names["ID 5 (leg 4)"]["wire"]
    assert not any(x["name"].startswith("ID 1 ") for x in bad)  # the other drives are not blamed


def test_a_whole_silent_bus_is_one_line_about_its_cable_and_its_error_counter_says_no_ack():
    m = CMachine(None, booted=True)
    m.boot()
    for leg in (3, 4, 5):
        m.world.fault(leg, "mute")
    m.app.set_ec(1, 128, 0)  # the bus's TEC at the no-ACK value (the G474's ECR)
    bad = _failing(_run(m))
    bus = next(x for x in bad if x["name"].startswith("FDCAN1 (") and x["name"].endswith("drives"))
    assert "all 3 drives silent" in bus["wire"] and "cable" in bus["wire"]
    assert not any(x["name"].startswith("ID 4 (") or x["name"].startswith("ID 6 (") for x in bad)  # one line for the bus, not three
    err = next(x for x in bad if x["name"].startswith("FDCAN1 (") and x["name"].endswith("errors"))
    assert err["value"] == "TEC 128 REC 0" and "no ACK" in err["wire"]


def test_error_counters_alone_fail_their_bus_line():
    m = CMachine(None, booted=True)
    m.boot()
    m.app.set_ec(0, 0, 96)  # bus 0 (FDCAN2): REC rising, the bad-frame case
    bad = _failing(_run(m))
    err = next(x for x in bad if x["name"].startswith("FDCAN2 (") and x["name"].endswith("errors"))
    assert err["value"] == "TEC 0 REC 96" and "bad frames" in err["wire"]


def test_two_swapped_addresses_are_seen_as_motion_not_as_a_silent_drive():
    """Drive IDs 4 and 5 exchanged on their legs while the CONFIG says identity: the wrong drive follows each leg's target, the platform
    moves at rest, and no drive is silent (each answers with its own ID). The motion tier (legmap) is the test for which leg is which."""
    m = CMachine(None, booted=True, addr=[1, 2, 3, 5, 4, 6])
    m.boot()
    bad = _failing(_run(m))
    assert any(x["name"] == "encoders still" for x in bad)
    assert not any("silent" in x["value"] for x in bad)


def test_the_check_writes_nothing(tmp_path):
    path = tmp_path / "calibration.json"
    doc = {"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0] * 6, "zero": [0.0] * 6, "rev": 7}
    path.write_text(json.dumps(doc))
    before = path.read_bytes()
    m = CMachine(None, booted=True)
    m.boot()
    _run(m)
    assert path.read_bytes() == before
