"""`real:sn:<serial>`: the spec names the G474 by its USB serial number; the port is found when the machine is opened, and a G474
that is not plugged in is `NoDevice` (a refusal the hub can retry, not a crash). Port lists are fakes: no hardware."""

from types import SimpleNamespace

import pytest

from host.session import machsel


def port(device: str, serial: str | None):
    return SimpleNamespace(device=device, serial_number=serial)


def test_sn_spec_parses_and_prints_back():
    spec = machsel.parse("real:sn:D6B0C1")
    assert spec.kind == "real" and spec.device is None and spec.serial == "D6B0C1"
    assert str(spec) == "real:sn:D6B0C1"


def test_sn_spec_resolves_to_the_port_that_carries_the_serial():
    spec = machsel.parse("real:sn:D6B0C1")
    ports = [
        port("/dev/cu.Bluetooth", None),
        port("/dev/cu.usbmodem11301", "D6B0C1"),
        port("/dev/cu.usbmodem2", "OTHER"),
    ]
    got = machsel.resolve(spec, ports)
    assert got.device == "/dev/cu.usbmodem11301" and got.serial == "D6B0C1" and got.kind == "real"


def test_an_unplugged_g474_is_no_device_not_a_crash():
    spec = machsel.parse("real:sn:D6B0C1")
    with pytest.raises(machsel.NoDevice, match="D6B0C1"):
        machsel.resolve(spec, [port("/dev/cu.usbmodem2", "OTHER")])
    assert issubclass(machsel.NoDevice, machsel.MachineRefused)


def test_a_port_spec_and_the_other_kinds_are_returned_as_they_are():
    for text in ("real:/dev/cu.usbmodem1", "emu"):
        spec = machsel.parse(text)
        assert machsel.resolve(spec, []) is spec


def test_empty_serial_is_refused():
    with pytest.raises(ValueError, match="serial number"):
        machsel.parse("real:sn:")
