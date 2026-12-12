"""The wiring check over the emulator's pty and the real link's code (host/served/realsession.py Session on `emu`): the same lines the sim gives
(tests/test_wiring.py), with the faults the emulator takes by its stdin (host/emu/emulator.py: `fault`, `ec`) and its `--addr` wiring."""

import json

import pytest

from core import paths

from host.calrun import wiring as W
from host.session import machsel
from host.served.realsession import Session
from tests.emufix import SCALE, powered


def _check(s):
    return W.check(s.machine, s.calib, s.clock.sleep)


@pytest.fixture(scope="module")
def sess():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}))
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


def test_a_silent_bus_on_the_emulator_is_one_line_about_its_cable(sess):
    """Legs 3-5 (IDs 4-6, FDCAN1) muted and the bus's TEC at no-ACK: one bus line, not three drive lines."""
    for leg in (3, 4, 5):
        sess.emulator.command(f"fault {leg} mute")
    sess.emulator.command("ec 1 128 0")
    bad = {x["name"]: x for x in _check(sess) if not x["ok"]}
    bus = [n for n in bad if n.startswith("FDCAN1 (") and n.endswith("drives")]
    assert bus and "cable" in bad[bus[0]]["wire"], sorted(bad)
    assert not any(n.startswith(("ID 4 (", "ID 5 (", "ID 6 (")) for n in bad), sorted(bad)


def test_a_swap_of_two_ids_on_the_emulator_fails_their_landing_lines(tmp_path, monkeypatch):
    """A cold emulator with IDs 4 and 5 exchanged (--addr), against the identity emulator's landing as the file records it. The identity
    run's landing is read the same way the bring-up writes it (homing.landing_deg, deg)."""
    import numpy as np

    from host.cal import calstore  # noqa: F401  (the file's reader is calreads.store; the test writes the file it reads)

    def landing_of(addr):
        s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"seed": 3, **({"addr": addr} if addr else {})}))
        try:
            return s, np.degrees(s.machine.status().q).tolist(), s.calib
        except Exception:
            s.close()
            raise

    s0, landing, calib0 = landing_of(None)
    s0.close()
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps({**calib0.to_json(), "rev": 1, "homing": {"landing_deg": landing, "landing_spread_deg": 0.1}}))
    monkeypatch.setattr(paths, "calibration_path", lambda: path)
    s1, _, _ = landing_of([1, 2, 3, 5, 4, 6])
    try:
        landing = W.landing_of({"homing": {"landing_deg": landing, "landing_spread_deg": 0.1}})
        bad = {x["name"] for x in W.check(s1.machine, s1.calib, s1.clock.sleep, landing=landing) if not x["ok"]}
    finally:
        s1.close()
    assert {"ID 4 (leg 3) at landing", "ID 5 (leg 4) at landing"} <= bad, sorted(bad)
