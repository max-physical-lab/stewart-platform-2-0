"""The bring-up writes host/calib.py's file, not a parallel one: the host's four fields are derived from the steps' sections and
validated there at every save; `--real` lands where the host looks; `can` records live from the emulated G474 (host/machsel.py)."""

import json

import numpy as np
import pytest

from host import calib, machsel
from ident import bringup
from ident.calfile import CalFile, Outcome, Refused
from ident.ctx import Ctx


def ok(**kw) -> Outcome:
    o = Outcome(**kw)
    o.check("x", 1, "== 1", True)
    return o


PERM, SIGN = [2, 0, 1, 5, 3, 4], [1, -1, 1, 1, -1, -1]  # address a drives leg PERM[a], +q turns it by SIGN[a]


def leg_map():
    return {"leg_map": {"leg_of_address": PERM, "sign_of_address": SIGN, "confirmed": True, "step_deg": 3.0}}


def test_the_hosts_four_fields_come_from_the_sections_and_the_host_loads_the_file(tmp_path):
    f = CalFile(tmp_path / "calibration.json", "real")
    f.record("can", ok(), "real")
    f.record("legmap", ok(sections=leg_map()), "real")
    assert f.data["legmap"] == [PERM.index(leg) + 1 for leg in range(6)]  # legmap[leg] = the address that drives it
    assert [f.data["sign"][PERM[a]] for a in range(6)] == SIGN
    with pytest.raises(calib.CalibrationError, match="turns"):
        calib.load(f.path)  # incomplete: the host refuses, naming the step
    f.record("homing", ok(sections={"homing": {"turns": [0, -1, 2, 0, 0, 1]}}), "real")
    f.record("level", ok(sections={"zero": [0.01, -0.02, 0, 0.03, 0, -0.01], "zero_cov": np.eye(6).tolist()}), "real")
    c = calib.load(f.path)
    assert c.turns == (0, -1, 2, 0, 0, 1) and c.zero[1] == -0.02 and c.legmap == tuple(f.data["legmap"])
    assert c.config().crc  # what the G474 is configured with
    assert json.loads(f.path.read_text())["steps"]["level"]["status"] == "done"  # provenance rides in the same file


def test_a_result_the_host_would_refuse_fails_its_own_gate_and_stores_nothing(tmp_path):
    f = CalFile(tmp_path / "calibration.json", "real")
    f.record("legmap", ok(sections=leg_map()), "real")
    f.record("homing", ok(sections={"homing": {"turns": [0] * 6}}), "real")
    f.record("level", ok(sections={"zero": [0.5, 0, 0, 0, 0, 0]}), "real")  # 29 deg of crank: a wrong turn count, not a zero
    assert f.status("level") == "failed" and f.get("zero") is None
    bad = [c for c in f.data["steps"]["level"]["gate"]["checks"] if not c["ok"]]
    assert bad and "host/calib.py" in bad[0]["name"] and "zero" in bad[0]["value"]


def test_real_lands_where_the_host_looks_and_status_says_what_the_host_makes_of_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "hostcal.json"))
    path, d = bringup._paths("real", None)
    assert path == tmp_path / "hostcal.json" and d == tmp_path / "bringup"
    assert bringup.main(["can", "--real"]) == 3  # no recording yet: it says what to record, nothing is written for the host
    assert bringup.main(["status", "--real"]) == 0
    assert "host/calib.py:" in capsys.readouterr().out


def test_can_records_live_from_the_emulated_g474_through_machsel(tmp_path):
    from ident.live import record_can
    from ident.step_can import analyse_can
    ctx = Ctx(tmp_path, "real", CalFile(tmp_path / "calibration.json", "real"), None, {"scale": 0.25})
    record_can(ctx, machsel.parse("emu"))
    o = analyse_can(ctx)
    assert o.ok, [c for c in o.checks if not c.ok]
    assert o.values["state"] == "off" and o.sections["can"]["addresses"] == [1, 2, 3, 4, 5, 6]


PLACEHOLDER = {"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "zero": [0.0] * 6, "meta": {"placeholder": True}}


def test_the_flow_does_not_get_around_the_hosts_gate_for_the_real_machine(tmp_path, capsys):
    from ident.live import calibration_so_far
    real = machsel.parse("real:/dev/cu.nonexistent")
    f = tmp_path / "calibration.json"
    ctx = Ctx(tmp_path, "real", CalFile(f, "real"), None, {})
    with pytest.raises(Refused, match="no calibration|missing|incomplete|legmap"):  # no valid file: no link, no identity fallback
        calibration_so_far(ctx, real)
    f.write_text(json.dumps({**json.loads(f.read_text() if f.exists() else "{}"), **PLACEHOLDER, "kind": "real", "steps": {}, "seq": 0}))
    ctx = Ctx(tmp_path, "real", CalFile(f, "real"), None, {})
    with pytest.raises(Refused, match="placeholder"):  # valid but unsigned
        calibration_so_far(ctx, real)
    assert bringup.main(["can", "--real", "--dir", str(tmp_path), "--machine", "real:/dev/cu.nonexistent"]) == 2
    assert "placeholder" in capsys.readouterr().err
    ctx.cal.data["meta"]["signed_off"] = True  # the operator's own word, in the file
    ctx.cal.save()
    c, _ = calibration_so_far(Ctx(tmp_path, "real", CalFile(f, "real"), None, {}), real)
    assert c.is_identity and c.meta["signed_off"] is True


def test_measured_fields_replace_the_operators_placeholder_and_its_signoff(tmp_path):
    f = CalFile(tmp_path / "calibration.json", "real")
    f.data.update({k: PLACEHOLDER[k] for k in ("legmap", "sign", "turns", "zero")})
    f.data["meta"].update({"placeholder": True, "signed_off": True})
    f.record("legmap", ok(sections=leg_map()), "real")
    f.record("homing", ok(sections={"homing": {"turns": [0, -1, 2, 0, 0, 1]}}), "real")
    assert f.data["meta"]["placeholder"] and f.data["meta"]["signed_off"]  # zero is still the placeholder's
    f.record("level", ok(sections={"zero": [0.01, -0.02, 0, 0.03, 0, -0.01]}), "real")
    meta = calib.load(f.path).meta
    assert "placeholder" not in meta and "signed_off" not in meta  # measured: it needs no sign-off (and is not the identity)
    calib.require_signed(calib.load(f.path))
