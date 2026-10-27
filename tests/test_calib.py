"""The real machine's calibration file (host/calib.py) and the machine choice that gates on it (host/machsel.py)."""

import json

import pytest

from host import calib, machsel

GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "meta": {"by": "test"}}


def test_a_good_calibration_validates_and_round_trips_through_a_file(tmp_path):
    c = calib.validate(GOOD)
    assert c.legmap == (2, 1, 3, 4, 5, 6) and c.zero_error[5] == -0.1
    path = calib.save(c, tmp_path / "c.json")
    assert calib.load(path) == c and json.loads(path.read_text())["version"] == 1
    assert c.config(5).addr == c.legmap and c.config().crc == calib.load(path).config().crc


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


def test_the_gate_lets_a_valid_calibration_and_the_emulator_and_the_simulator_through(tmp_path, monkeypatch):
    path = calib.save(calib.validate(GOOD), tmp_path / "c.json")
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
