"""The sign-off gate (host/calsign.py): a store file's sign-off is bound to the wiring it was made for; a flat file keeps `meta.signed_off`."""

import copy
import io
import json
import sys
from dataclasses import replace

import numpy as np
import pytest

from host import calcli, calib, calsign, machsel, rezero
from host.calstore import CalStore, Conflict
from host.realsession import Session
from host.realtwin import rig_of
from ident.calfile import CalFile, Outcome

PERM, SIGN = [2, 0, 1, 5, 3, 4], [1, -1, 1, 1, -1, -1]  # address a drives leg PERM[a], +q turns it by SIGN[a]
ZERO = [0.01, -0.02, 0.0, 0.03, 0.0, -0.01]
REAL = machsel.parse("real:/dev/null")
GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "meta": {"by": "test"}}
FELIX = {"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0, -1, -1, -1, 0, -1], "zero": [0.01, -0.02, 0.0, 0.0, 0.0, 0.0],
         "current_ma": [3000] * 6, "meta": {"signed_off": True, "measured": False, "note": "sign NOT measured (+1 assumed)"}}


def ok(**kw) -> Outcome:
    o = Outcome(**kw)
    o.check("x", 1, "== 1", True)
    return o


def legmap(confirmed=True, perm=PERM) -> dict:
    return {"leg_map": {"leg_of_address": perm, "sign_of_address": SIGN, "confirmed": confirmed, "step_deg": 3.0}}


def measured(tmp_path, confirmed=True, perm=PERM) -> CalFile:
    """A store file whose four steps ran: legmap, homing, level (the operator has not signed it yet)."""
    f = CalFile(tmp_path / "calibration.json", "real")
    f.record("can", ok(), "real")
    f.record("legmap", ok(sections=legmap(confirmed, perm)), "real")
    f.record("homing", ok(sections={"homing": {"turns": [0, -1, 2, 0, 0, 1]}}), "real")
    f.record("level", ok(sections={"zero": ZERO}), "real")
    return f


def flat(path, raw: dict) -> None:
    path.write_text(json.dumps(raw))


def host_write(path, actor: str, keys: tuple[str, ...], **fields) -> None:
    """What the host's writers do: one set of keys through the store (write_host), the rest of the file as it is."""
    calib.write_host(replace(calib.load(path), **fields), keys, actor, "test", path)


def test_unconfirmed_legmap_refused_on_real(tmp_path):
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    f.record("legmap", ok(sections=legmap(confirmed=False)), "real")  # the same wiring measured again, and not confirmed
    assert calib.load(f.path).gate["code"] == "unconfirmed_legmap"
    with pytest.raises(machsel.MachineRefused, match=r"\[unconfirmed_legmap\]"):
        machsel.gate(REAL, f.path)
    with pytest.raises(calib.CalibrationError, match="legmap-step"):
        calsign.signoff(f.store, "the operator", "legmap-step")  # not confirmed: the sign-off itself is refused
    assert CalStore(f.path).read()["signoff"]["leg_map_seq"] < CalStore(f.path).read()["steps"]["legmap"]["seq"]


def test_legmap_change_voids_signoff(tmp_path):
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    assert calib.load(f.path).gate["code"] == "signed"
    f.record("legmap", ok(sections=legmap(True, [1, 0, 2, 3, 4, 5])), "real")  # another arrangement of the same legs
    assert calib.load(f.path).gate["code"] == "stale_signoff"
    with pytest.raises(machsel.MachineRefused, match="stale_signoff"):
        machsel.gate(REAL, f.path)


def test_zero_turns_current_changes_keep_signoff(tmp_path):
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    host_write(f.path, "host:rezero", ("turns",), turns=(1, -1, 2, 0, 0, 1))
    host_write(f.path, "host:trim", ("zero",), zero=(0.02,) * 6)
    host_write(f.path, "host:current", ("current_ma",), current_ma=(1000,) * 6)
    g = calib.load(f.path)
    assert g.gate["code"] == "signed" and g.turns == (1, -1, 2, 0, 0, 1)


def test_legacy_signed_flat_file_still_opens(tmp_path):
    path = tmp_path / "calibration.current.json"
    flat(path, FELIX)
    g = calib.load(path)
    assert g.gate["code"] == "legacy_signed" and len(g.gate["warnings"]) == 1 and g.gate["legacy"]
    assert machsel.gate(REAL, path) is not None


def test_legacy_flat_file_without_signed_off_is_refused(tmp_path):
    path = tmp_path / "flat.json"
    flat(path, GOOD)
    assert calib.load(path).gate["code"] == "unsigned"
    with pytest.raises(machsel.MachineRefused, match="signed_off"):
        machsel.gate(REAL, path)


def test_empty_steps_counts_as_legacy(tmp_path):
    path = tmp_path / "empty.json"
    flat(path, {**FELIX, "steps": {}, "seq": 0})
    assert calib.load(path).gate["code"] == "legacy_signed"  # (the shape test_ident_hostcalib writes: steps {} and a signed_off)
    flat(path, {**GOOD, "steps": {}, "meta": {"signed_off": True}})
    assert calib.load(path).gate["code"] == "legacy_signed"


def test_operator_basis_only_without_legmap_section(tmp_path):
    path = tmp_path / "calibration.json"
    f = CalFile(path, "real")
    f.record("can", ok(), "real")  # the steps are there, the leg map is not measured
    CalStore(path).update("host:save", "the four fields, typed by hand", lambda d: d.update({k: GOOD[k] for k in ("legmap", "sign", "turns", "zero")}))
    assert calib.load(path).gate["code"] == "unsigned"
    calsign.signoff(CalStore(path), "the operator", "operator")
    assert calib.load(path).gate["code"] == "signed"
    (tmp_path / "measured").mkdir()
    g = measured(tmp_path / "measured")  # a leg map was measured: operator is not enough, so it is refused and nothing is written
    with pytest.raises(calib.CalibrationError, match="legmap-step"):
        calsign.signoff(g.store, "the operator", "operator")
    assert "signoff" not in CalStore(g.path).read()


def test_restore_does_not_bring_back_a_signoff(tmp_path):
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    signed = f.store.rev()
    f.record("legmap", ok(sections=legmap(True, [1, 0, 2, 3, 4, 5])), "real")  # re-wired: the sign-off is stale
    f.store.restore(signed, "cal:restore", "undo the re-wiring")  # the old wiring is back: its old sign-off would verify again, so it must not come back
    assert "signoff" not in CalStore(f.path).read() and calib.load(f.path).gate["code"] == "unsigned"


def test_a_hand_edit_is_foreign_and_adopt_clears_the_signoff(tmp_path, capsys):
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    doc = json.loads(f.path.read_text())
    doc["legmap"] = list(reversed(doc["legmap"]))  # another permutation of the same legs
    doc["signoff"]["wiring"] = calsign.wiring_hash(doc["legmap"], doc["sign"])  # a forged binding to the new wiring
    f.path.write_text(json.dumps(doc))
    assert calib.load(f.path).gate["code"] == "foreign"
    with pytest.raises(machsel.MachineRefused, match=r"\[foreign\]"):
        machsel.gate(REAL, f.path)
    assert calcli.main(["--path", str(f.path), "adopt", "--by", "the operator"]) == 0
    assert "signoff" not in CalStore(f.path).read() and calib.load(f.path).gate["code"] == "unsigned"
    assert "adopted as rev" in capsys.readouterr().out


def test_signoff_needs_by_and_no_pending(tmp_path):
    f = measured(tmp_path)
    with pytest.raises(calib.CalibrationError, match="--by"):
        calsign.signoff(f.store, "  ", "legmap-step")
    f.store.begin("rezero", "host:rezero", {}, expect_rev=None)
    with pytest.raises(calib.CalibrationError, match="pending"):
        calsign.signoff(f.store, "the operator", "legmap-step")
    assert "signoff" not in CalStore(f.path).read()


def test_meta_signed_off_is_ignored_in_store_format(tmp_path):
    f = measured(tmp_path)
    CalStore(f.path).update("host:save", "the flat flag, in a store file", lambda d: d["meta"].update(signed_off=True))
    g = calib.load(f.path)
    assert not g.gate["ok"] and g.gate["code"] == "unsigned" and any("ignored" in w for w in g.gate["warnings"])
    with pytest.raises(machsel.MachineRefused, match=r"\[unsigned\]"):
        machsel.gate(REAL, f.path)


def test_signoff_writes_the_binding_and_the_writer(tmp_path):
    f = measured(tmp_path)
    doc = calsign.signoff(f.store, "the operator", "legmap-step", "checked against the wiring")
    so = doc["signoff"]
    assert so["wiring"] == calsign.wiring_hash(doc["legmap"], doc["sign"]) and so["leg_map_seq"] == doc["steps"]["legmap"]["seq"]
    assert doc["write"]["actor"] == "cal:signoff" and so["by"] == "the operator" and so["pid"] and so["host"]


def test_signoff_refuses_a_stale_rev(tmp_path):
    f = measured(tmp_path)
    shown = f.store.rev()
    host_write(f.path, "host:trim", ("zero",), zero=(0.02,) * 6)  # the operator was shown `shown`; the file moved on
    with pytest.raises(Conflict):
        calsign.signoff(f.store, "the operator", "legmap-step", expect_rev=shown)


def test_calcli_signoff_needs_a_tty_and_the_typed_rev(tmp_path, monkeypatch, capsys):
    class Tty(io.StringIO):
        def isatty(self):
            return True
    f = measured(tmp_path)
    args = ["--path", str(f.path), "signoff", "--by", "the operator", "--basis", "legmap-step"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{f.store.rev()}\n"))  # no terminal: refused whatever is typed
    assert calcli.main(args) == 2 and "signoff_needs_tty" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stdin", Tty("99\n"))  # a terminal, but not the rev shown
    assert calcli.main(args) == 2 and "signoff_needs_tty" in capsys.readouterr().err
    assert "signoff" not in CalStore(f.path).read()
    monkeypatch.setattr(sys, "stdin", Tty(f"{f.store.rev()}\n"))
    assert calcli.main(args) == 0
    assert calib.load(f.path).gate["code"] == "signed"


def test_adopt_takes_in_a_foreign_write(tmp_path, monkeypatch, capsys):
    f = measured(tmp_path)
    rev = f.store.rev()
    flat(f.path, GOOD)  # an older program rewrote the file: no rev, while the history reaches `rev`
    assert calcli.main(["--path", str(f.path), "adopt", "--by", "the operator"]) == 0
    doc = CalStore(f.path).read()
    assert doc["rev"] == rev + 1 and doc["write"]["actor"] == "adopt" and doc["legmap"] == GOOD["legmap"]
    assert "adopted as rev" in capsys.readouterr().out


def test_a_refused_signoff_writes_nothing_to_a_flat_file(tmp_path):
    path = tmp_path / "flat.json"
    flat(path, {**GOOD, "meta": {"signed_off": True}})
    with pytest.raises(calib.CalibrationError):
        calsign.signoff(CalStore(path), "", "operator")  # (no name: refused before anything is written)
    assert "signoff" not in CalStore(path).read() and calib.load(path).gate["code"] == "legacy_signed"


def test_a_signoff_with_no_history_is_foreign(tmp_path):
    import shutil  # noqa: PLC0415 (only this test removes a history)
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    shutil.rmtree(f.store.history_dir)  # a hand-written file with a sign-off and no store history: forged, not the store's
    with pytest.raises(machsel.MachineRefused, match=r"\[foreign\]"):
        machsel.gate(REAL, f.path)


def rig_at(crank: float | None = None, shift: float = 0.0) -> dict:
    """rig.json (the assets: crank 108.6 mm) with a change: every crank's length `crank`, and leg 0's pivot moved `shift` mm in x."""
    r = copy.deepcopy(rig_of())
    for leg in r["legs"]:
        if crank is not None:
            leg["crank_len"] = crank
    r["legs"][0]["pivot"][0] += shift
    return r


def stamped(tmp_path, rig: dict):
    """A signed store file whose geometry stamp is `rig`'s (the restamp a person runs after checking the numbers)."""
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    CalStore(f.path, calsign.geom_of(rig)).update("cal:restamp", "stamp the geometry", lambda d: None)
    return f.path


def test_geom_mismatch_refused(tmp_path):
    path = stamped(tmp_path, rig_at(crank=108.6))
    assert calib.load(path).gate["ok"]
    with pytest.raises(machsel.MachineRefused, match=r"\[geom_mismatch\]") as e:  # the oscar rig (68.8) against felix's stamp (108.6)
        machsel.gate(REAL, path, rig_at(crank=68.8))
    assert "108.6" in str(e.value) and "68.8" in str(e.value)
    assert machsel.gate(REAL, path, rig_at(crank=108.6, shift=0.05)) is not None  # 0.05 mm is within the tolerance


def test_missing_stamp_warns(tmp_path):
    f = measured(tmp_path)
    calsign.signoff(f.store, "the operator", "legmap-step")
    g = machsel.gate(REAL, f.path, rig_at())  # a signed file with no stamp: a warning, not a refusal
    assert g is not None and g.gate["ok"] and any("no geometry stamp" in w for w in g.gate["warnings"])


def test_geom_detects_crank_rest_deg(tmp_path):
    path = stamped(tmp_path, rig_at())
    moved = rig_at()
    moved["legs"][0]["lower"][1] += 1.0  # crank_rest_deg moved the lower joint; the crank length did not
    with pytest.raises(machsel.MachineRefused, match=r"\[geom_mismatch\].*lower"):
        machsel.gate(REAL, path, moved)


def test_rezero_stamps_geom(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.open(machsel.parse("emu"), scale=0.25, emu={"plant": "crude", "seed": 3}, prepare=False)
    try:
        s.clock.sleep(5.0)  # booted: off
        s.geom = calsign.geom_of(rig_of())
        before = s.machine.status().q.copy()
        rezero.rezero(s, before + np.array([2, 0, 0, 0, 0, 0]) * rezero.TURN, [0])
        assert CalStore(tmp_path / "cal.json").read()["geom"] == calsign.geom_of(rig_of())
    finally:
        s.close()
