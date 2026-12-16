"""The G474 is named by its USB serial (`SP2_MACHINE=real:sn:<SN>`), never by a port path, so a renamed port with the same serial still opens
(host/session/machsel.py resolve: the port is found among the USB serial ports at open). The live case: the G474 moved to its own root port and went from
/dev/cu.usbmodem11301 to /dev/cu.usbmodem101. Pure: the port list is a fake (machsel.resolve's `ports`)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from host.session import machsel


@dataclass
class Port:
    device: str
    serial_number: str | None


SN = "ABC123XYZ"


def test_the_spec_names_the_g474_by_its_serial_not_a_path():
    spec = machsel.parse(f"real:sn:{SN}")
    assert spec.kind == "real" and spec.serial == SN and spec.device is None


def test_a_renamed_port_with_the_same_serial_is_the_one_that_opens():
    """The 2026-11-29 event: the G474 moved to a root port and its device name changed: the spec still resolves to it."""
    spec = machsel.parse(f"real:sn:{SN}")
    after_move = [Port("/dev/cu.usbmodem101", SN), Port("/dev/cu.Bluetooth-Incoming-Port", None)]
    resolved = machsel.resolve(spec, ports=after_move)
    assert resolved.device == "/dev/cu.usbmodem101" and resolved.serial == SN


def test_the_old_name_is_not_needed_and_another_device_is_never_taken():
    spec = machsel.parse(f"real:sn:{SN}")
    other = [Port("/dev/cu.usbmodem11301", "SOMEONE-ELSE"), Port("/dev/cu.usbmodem101", "ANOTHER")]
    with pytest.raises(machsel.NoDevice):
        machsel.resolve(spec, ports=other)  # no port carries that serial: refused, not a guess at the name


def test_a_device_path_is_not_looked_up_by_serial():
    spec = machsel.parse("real:/dev/cu.usbmodem101")
    assert (
        machsel.resolve(spec, ports=[Port("/dev/cu.usbmodem11301", SN)]).device == "/dev/cu.usbmodem101"
    )  # the path as given
