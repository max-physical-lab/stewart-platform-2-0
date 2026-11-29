"""The real machine's calibration file (host/calib.py) and the machine choice that gates on it (host/machsel.py)."""

import ast
import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

from host import calib, calstore, machsel
from host.realtwin import rig_of

GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "meta": {"by": "test"}}


def test_a_good_calibration_validates_and_round_trips_through_a_file(tmp_path):
    c = calib.validate(GOOD)
    assert c.legmap == (2, 1, 3, 4, 5, 6) and c.zero_error[5] == -0.1
    path = calib.save(c, tmp_path / "c.json")
    assert calib.load(path) == c and json.loads(path.read_text())["version"] == 1
    assert c.config(5).addr == c.legmap and c.config().crc == calib.load(path).config().crc


def test_the_working_current_defaults_to_3000_travels_in_the_config_and_changes_its_crc(tmp_path):
    c = calib.validate(GOOD)
    assert c.current_ma == (3000,) * 6 and c.config().current == (3000,) * 6  # (a file without it: what the drives' flash holds)
    low = calib.validate({**GOOD, "current_ma": [1000, 1000, 1000, 500, 100, 3000]})
    assert low.config().current == (1000, 1000, 1000, 500, 100, 3000) and low.config().crc != c.config().crc
    assert calib.load(calib.save(low, tmp_path / "c.json")) == low  # (written out and read back)


@pytest.mark.parametrize("bad", [[1000] * 5, [99] * 6, [3001] * 6, [1000.0] * 6, [True] * 6, "1000", None])
def test_a_working_current_outside_100_to_3000_mA_or_not_one_per_leg_is_refused(bad):
    with pytest.raises(calib.CalibrationError, match="current_ma"):
        calib.validate({**GOOD, "current_ma": bad})


@pytest.mark.parametrize("field, bad, names", [
    ("legmap", [1, 1, 3, 4, 5, 6], "§1"), ("legmap", [0, 1, 2, 3, 4, 5], "permutation"), ("legmap", [1, 2, 3], "list of 6"),
    ("sign", [1, 1, 1, 1, 1, 2], r"\+1 or -1"), ("sign", [1.0] * 6, r"\+1 or -1"),
    ("turns", [0, 0, 0, 0, 0, 99], "§1.1"), ("turns", [0.5] * 6, "whole numbers"),
    ("zero", [0, 0, 0, 0, 0, 0.5], "wrong turn"), ("zero", [0, 0, 0, 0, 0, float("nan")], "finite"), ("zero", None, "§2"),
])
def test_a_wrong_field_is_refused_naming_the_field_and_the_bring_up_step(field, bad, names):
    with pytest.raises(calib.CalibrationError, match=names):
        calib.validate({**GOOD, field: bad})


def test_wrong_version_missing_field_and_not_an_object_are_refused():
    for raw in ({**GOOD, "version": 2}, {k: v for k, v in GOOD.items() if k != "turns"}, [], {**GOOD, "meta": 3}):
        with pytest.raises(calib.CalibrationError):
            calib.validate(raw)


def test_parse_takes_sim_emu_and_real_with_a_device_only():
    assert machsel.parse(None).kind == "sim" and machsel.parse("emu").kind == "emu"
    r = machsel.parse("real:/dev/cu.usbmodem1101")
    assert (r.kind, r.device) == ("real", "/dev/cu.usbmodem1101") and str(r) == "real:/dev/cu.usbmodem1101"
    for bad in ("real", "real:", "sim:/dev/x", "emu:/dev/x", "usb", "sim,real"):
        with pytest.raises(ValueError, match="--machine"):
            machsel.parse(bad)


def test_the_real_machine_is_refused_without_a_calibration_and_the_message_names_the_steps(tmp_path):
    with pytest.raises(machsel.MachineRefused) as e:
        machsel.gate(machsel.parse("real:/dev/null"), tmp_path / "none.json")
    msg = str(e.value)
    assert "refusing to start the real machine" in msg and str(tmp_path / "none.json") in msg
    assert all(step in msg for step in ("§1 ", "§1.1", "§2", "ident/legmap.py", "ident/turns.py", "ident/homing.py"))
    (tmp_path / "bad.json").write_text(json.dumps({**GOOD, "sign": [1] * 5}))
    with pytest.raises(machsel.MachineRefused, match="sign"):
        machsel.gate(machsel.parse("real:/dev/null"), tmp_path / "bad.json")
    (tmp_path / "junk.json").write_text("{not json")
    with pytest.raises(machsel.MachineRefused, match="cannot be read"):
        machsel.gate(machsel.parse("real:/dev/null"), tmp_path / "junk.json")


SIGNED = {**GOOD, "meta": {"by": "test", "signed_off": True}}  # (the flat flag: a store-written file ignores it, see test_calsign.py)


def test_the_gate_lets_a_valid_calibration_and_the_emulator_and_the_simulator_through(tmp_path, monkeypatch):
    from host import calsign  # noqa: PLC0415
    from host.calstore import CalStore  # noqa: PLC0415
    path = calib.save(calib.validate(SIGNED), tmp_path / "c.json")
    calsign.signoff(CalStore(path), "the operator", "operator")  # a file the store wrote is signed through the store
    got = machsel.gate(machsel.parse("real:/dev/null"), path)
    assert got is not None and got.legmap[0] == 2
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    env = machsel.gate(machsel.parse("real:/dev/null"))
    assert env is not None and env.sign[1] == -1  # (the environment names the file)
    assert machsel.gate(machsel.parse("emu")) is calib.IDENTITY and machsel.gate(machsel.parse("sim")) is None


def test_the_server_command_line_keeps_its_positional_port_and_addr(capsys):
    assert machsel.server_args([]) == (8710, "127.0.0.1", machsel.MachineSpec("sim"))
    assert machsel.server_args(["9000", "100.1.2.3", "--machine", "emu"]) == (9000, "100.1.2.3", machsel.MachineSpec("emu"))
    with pytest.raises(SystemExit):
        machsel.server_args(["--machine", "real"])
    assert "needs the device" in capsys.readouterr().err


def test_a_placeholder_or_identity_file_is_refused_for_the_real_machine_unless_signed_off(tmp_path):
    ident = {"version": 1, "legmap": [1, 2, 3, 4, 5, 6], "sign": [1] * 6, "turns": [0] * 6, "zero": [0.0] * 6}
    placeholder = {**GOOD, "meta": {"placeholder": True}}
    for name, raw in (("identity", ident), ("placeholder", placeholder)):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(raw))
        with pytest.raises(machsel.MachineRefused, match="nothing was measured") as e:
            machsel.gate(machsel.parse("real:/dev/null"), path)
        assert "signed_off" in str(e.value)
        signed = {**raw, "meta": {**raw.get("meta", {}), "signed_off": True}}
        path.write_text(json.dumps(signed))
        assert machsel.gate(machsel.parse("real:/dev/null"), path) is not None
        path.write_text(json.dumps({**signed, "meta": {**signed["meta"], "signed_off": "yes"}}))  # (only the boolean true)
        with pytest.raises(machsel.MachineRefused):
            machsel.gate(machsel.parse("real:/dev/null"), path)
    path = tmp_path / "measured.json"
    path.write_text(json.dumps(GOOD))
    with pytest.raises(machsel.MachineRefused, match="signed_off"):  # a measured flat file is signed off too (DV5)
        machsel.gate(machsel.parse("real:/dev/null"), path)
    path.write_text(json.dumps({**GOOD, "meta": {"signed_off": True}}))
    got = machsel.gate(machsel.parse("real:/dev/null"), path)
    assert got is not None and got.legmap[0] == 2
    assert machsel.gate(machsel.parse("emu")) is calib.IDENTITY  # the emulator's identity wiring is its own


def test_save_is_atomic_a_failed_write_leaves_the_old_file_and_no_temporary(tmp_path, monkeypatch):
    path = calib.save(calib.validate(GOOD), tmp_path / "c.json")
    before = path.read_text()
    new = calib.validate({**GOOD, "turns": [0, 2, -2, 0, 0, 3]})

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(calstore.os, "replace", boom)
    with pytest.raises(OSError):
        calib.save(new, path)
    kept = {"c.json", ".c.json.lock", "c.history"}  # (the store's lock file and snapshots; no temporary)
    assert path.read_text() == before and {p.name for p in tmp_path.iterdir()} == kept
    monkeypatch.undo()
    calib.save(new, path)  # (built in code: no rev, so unchecked)
    assert calib.load(path).turns == new.turns and {p.name for p in tmp_path.iterdir()} == kept


def test_replace_keeps_rev_until_store_write(tmp_path):
    """A Calib made by dataclasses.replace carries the rev it was read at: only a store write moves it (R10)."""
    path = calib.save(calib.validate(GOOD), tmp_path / "c.json")
    c = calib.load(path)
    new = replace(c, turns=(1, 1, -2, 0, 0, 3))
    assert c.rev == 1 and new.rev == 1
    out = calib.write_host(new, ("turns",), "host:rezero", "test", path)
    assert out.rev == 2 and calib.load(path).rev == 2 and calib.load(path).turns == (1, 1, -2, 0, 0, 3)


def test_the_expected_firmware_hash_in_meta_is_an_int_or_a_hex_string():
    assert calib.validate({**GOOD, "meta": {"fw": "0xDEADBEEF"}}).expected_fw == 0xDEADBEEF
    assert calib.validate({**GOOD, "meta": {"fw": 5}}).expected_fw == 5 and calib.validate(GOOD).expected_fw is None
    for bad in ("zzz", -1, 2 ** 32, True, 1.5):
        with pytest.raises(calib.CalibrationError, match="meta.fw"):
            calib.validate({**GOOD, "meta": {"fw": bad}})


def test_the_server_passes_log_and_scale_through_to_the_real_session(capsys):
    assert machsel.server_cli(["--machine", "emu", "--scale", "0.5", "--log", "x.jsonl"]) == (8710, "127.0.0.1", machsel.MachineSpec("emu"), 0.5, "x.jsonl")
    with pytest.raises(SystemExit):
        machsel.server_cli(["--log", "x.jsonl"])  # (the simulated machine has no link to log)
    assert "--log and --scale" in capsys.readouterr().err


def test_turn_single_source():
    """One definition of a crank turn (host/calib.py), equal to the rig's gearbox: every other module imports it (a second `TURN =` is a second unit)."""
    root = Path(__file__).resolve().parent.parent
    defs = []
    for d in ("host", "ident", "vision", "tests"):
        for f in sorted((root / d).rglob("*.py")):
            for node in ast.parse(f.read_text(encoding="utf-8")).body:
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "TURN" for t in node.targets):
                    defs.append(f.relative_to(root).as_posix())
    assert defs == ["host/calib.py"]
    assert calib.TURN == pytest.approx(2 * math.pi / rig_of()["gearbox"]["ratio"])
