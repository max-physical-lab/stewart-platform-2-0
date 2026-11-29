"""The bring-up writes host/calib.py's file, not a parallel one: the host's four fields are derived from the steps' sections and
validated there at every save; `--real` lands where the host looks; `can` is not recorded from a link here (13 §A3: the hub's, P3.5c)."""

import json
from dataclasses import replace

import numpy as np
import pytest

from host import calib, calsign, machsel
from host.calstore import CalStore, Conflict
from ident import bringup
from host.refused import Refused
from ident.calfile import STEPS, CalFile, Outcome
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
    with pytest.raises(SystemExit):  # no link of its own any more (13 §A3): `can` is the hub's to record, or the human's
        bringup.main(["can", "--real", "--dir", str(tmp_path), "--machine", "real:/dev/cu.nonexistent"])
    calsign.signoff(CalStore(f), "the operator", "operator")  # (a store sign-off: the placeholder is the operator's, not the gate's)
    c, _ = calibration_so_far(Ctx(tmp_path, "real", CalFile(f, "real"), None, {}), real)
    assert c.is_identity and c.gate["code"] == "signed"


def test_measured_fields_need_an_explicit_signoff_bound_to_the_wiring(tmp_path):
    f = CalFile(tmp_path / "calibration.json", "real")
    f.data.update({k: PLACEHOLDER[k] for k in ("legmap", "sign", "turns", "zero")})
    f.data["meta"].update({"placeholder": True, "signed_off": True})
    f.record("legmap", ok(sections=leg_map()), "real")
    f.record("homing", ok(sections={"homing": {"turns": [0, -1, 2, 0, 0, 1]}}), "real")
    assert f.data["meta"]["placeholder"] and f.data["meta"]["signed_off"]  # zero is still the placeholder's
    f.record("level", ok(sections={"zero": [0.01, -0.02, 0, 0.03, 0, -0.01]}), "real")
    meta = calib.load(f.path).meta
    assert meta["placeholder"] and meta["signed_off"] and meta["measured"] == ["legmap", "sign", "turns", "zero"]  # recorded, not erased
    with pytest.raises(machsel.MachineRefused, match=r"\[unsigned\]"):  # a store file: the flat meta.signed_off does not count
        machsel.gate(machsel.parse("real:/dev/null"), f.path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    got = machsel.gate(machsel.parse("real:/dev/null"), f.path)
    assert got is not None and got.legmap == tuple(f.data["legmap"]) and got.gate["code"] == "signed"


ZERO = [0.01, -0.02, 0, 0.03, 0, -0.01]
SECTIONS = {"legmap": leg_map(), "homing": {"homing": {"turns": [0, -1, 2, 0, 0, 1]}}, "level": {"zero": ZERO}, "level-final": {"zero": ZERO}}


def built(tmp_path, upto="level") -> CalFile:
    """A bring-up file whose steps passed in the run's order, as far as `upto`."""
    f = CalFile(tmp_path / "calibration.json", "real")
    for s in STEPS[: STEPS.index(upto) + 1]:
        f.record(s, ok(sections=SECTIONS.get(s, {})), "real")
    return f


def host_write(f: CalFile, actor: str, **fields) -> None:
    """What the host's own writers do (rezero, trim): one key set through the store, the rest of the file untouched."""
    calib.write_host(replace(calib.load(f.path), **fields), tuple(fields), actor, "test", f.path)


def test_record_does_not_revert_rezero_turns(tmp_path):
    f = built(tmp_path, "level")
    host_write(f, "host:rezero", turns=(1, -1, 2, 0, 0, 1))  # the rezero relabelled leg 0 by a turn
    f.record("servo", ok(sections={"servo": {"kp": 1.0}}), "real")  # homing's old section is still in the file: it must not win
    on_disk = json.loads(f.path.read_text())
    assert on_disk["turns"] == [1, -1, 2, 0, 0, 1] and on_disk["homing"]["turns"] == [0, -1, 2, 0, 0, 1]
    assert on_disk["host_writes"]["turns"]["actor"] == "host:rezero" and on_disk["servo"] == {"kp": 1.0}


def test_dependent_steps_stale_after_rezero(tmp_path):
    f = built(tmp_path, "level-final")
    assert [f.status(s) for s in ("homing", "level", "level-final")] == ["done"] * 3  # (level-final wrote zero after level: level stays done)
    host_write(f, "host:rezero", turns=(1, -1, 2, 0, 0, 1))
    g = CalFile(f.path, "real")
    assert (g.status("homing"), g.status("level"), g.next_step()) == ("stale", "done", "homing")
    host_write(f, "host:rezero", zero=(0.02,) * 6)
    g = CalFile(f.path, "real")
    assert (g.status("level"), g.status("level-final")) == ("stale", "stale")
    for _ in range(2 * len(STEPS)):  # doing what next_step names ends: no step stays stale behind a later bring-up step's write
        if (n := g.next_step()) is None:
            break
        g.record(n, ok(sections=SECTIONS.get(n, {})), "real")
    assert g.next_step() is None


def test_record_conflicts_on_concurrent_host_write(tmp_path):
    f = CalFile(built(tmp_path, "level").path, "real")  # the bring-up opened the file here ...
    host_write(f, "host:trim", zero=(0.02,) * 6)  # ... the daemon trimmed after
    with pytest.raises(Conflict, match="host:trim") as e:
        f.record("level", ok(sections={"zero": ZERO}), "real")
    assert (e.value.kind, e.value.by) == ("rev", "host:trim") and calib.load(f.path).zero == (0.02,) * 6
    f.record("servo", ok(sections={"servo": {"kp": 1.0}}), "real")  # a step that writes no host key has nothing to conflict on


def test_dry_step_goes_through_the_store(tmp_path, monkeypatch):
    from ident import step_drive
    f = built(tmp_path, "can")
    out = Outcome(values={"peak_rpm": 120.0})
    out.check("x", 1, "== 1", True)
    monkeypatch.setattr(step_drive, "analyse_servo_dry", lambda ctx, scale: out)
    rev, n = f.rev, len(CalStore(f.path).history())
    assert bringup.dry_step(Ctx(tmp_path, "real", f), 0.25, True) == 0
    assert f.rev == rev + 1 and len(CalStore(f.path).history()) == n + 1
    on_disk = json.loads(f.path.read_text())
    assert on_disk["servo_dry"] == {"0.25": {"ok": True, "peak_rpm": 120.0, "mode": "real"}} and on_disk["write"]["actor"] == "bringup:servo-dry"


def test_a_failed_gate_still_records_a_failure_and_no_sections(tmp_path):
    f = built(tmp_path, "can")
    o = Outcome(sections={"never": 1})
    o.check("x", 2, "== 1", False)
    f.record("h5", o, "real")
    g = CalFile(f.path, "real")
    assert g.status("h5") == "failed" and g.get("never") is None and g.data["steps"]["h5"]["gate"]["ok"] is False
    assert g.rev == f.rev == 2 and len(CalStore(f.path).history()) == 2  # the failure is a rev of its own
