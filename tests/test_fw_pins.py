"""The host's copies of the firmware's numbers, pinned to firmware/g474/core/fw_cfg.h (the header's one reader: host/link/fwcfg.py).

A host module that keeps its own value must equal the header's; the firmware's refusals must quote the header's numbers, since
they are built from the macros (C preprocessing, so the test reads what the compiler sees)."""

import json
import re
import shutil
import subprocess

import pytest

from core import paths
from host.base import currents
from host.base.rate import FIRMWARE_HZ
from host.link import linkio, wiremsg
from host.link.fwcfg import CFG, CORE, const
from hw import can, drive


def test_the_working_current_bounds_are_the_firmwares():
    """host/base/currents.py is the owner of the bounds (its docstring forbids imports); the header's FW_CURRENT_MA_* must equal them."""
    assert const("CURRENT_MA_MIN") == currents.CURRENT_MIN
    assert const("CURRENT_MA_MAX") == currents.CURRENT_MAX
    assert const("CURRENT_MA_DEFAULT") == currents.CURRENT_DEFAULT


def test_the_host_silence_budget_is_the_firmwares_usb_fault():
    """linkio.FW_SILENCE_S is read from fw_cfg.h's FW_USB_FAULT; the expected value comes from a separate read of the header's text, not the parser."""
    m = re.search(r"^#define FW_USB_FAULT\s+([0-9.]+)\b", CFG.read_text(), re.M)
    assert m is not None and linkio.FW_SILENCE_S == float(m.group(1))


def test_the_firmware_refusals_quote_the_header_numbers():
    """fw_config.c builds its refusals from FW_MAX_TURNS and FW_CURRENT_MA_* (FW_STR): the preprocessed text must carry the same numbers."""
    cc = shutil.which("cc")
    if cc is None:
        pytest.skip("no C compiler: the refusals' text cannot be preprocessed")
    out = subprocess.run([cc, "-E", "-P", "-I", str(CORE), str(CORE / "fw_config.c")], capture_output=True, text=True, check=True).stdout
    messages = {"".join(re.findall(r'"([^"]*)"', args)) for args in re.findall(r'refuse\(f, ((?:"[^"\n]*"\s*)+)\)', out)}
    turns, lo, hi = int(const("MAX_TURNS")), int(const("CURRENT_MA_MIN")), int(const("CURRENT_MA_MAX"))
    assert f"a turn count is within +-{turns}" in messages
    assert f"origin: a turn count is within +-{turns}" in messages
    assert f"q_ref is finite and within +-{turns} turns" in messages
    assert f"a working current is within {lo}-{hi} mA" in messages


def test_the_drive_and_bus_timings_are_the_firmwares():
    """hw/drive.py and hw/can.py own the drive's and the buses' numbers (the Python model); the header's copies must equal them, and the
    firmware's tick must be the host's FIRMWARE_HZ (host/base/rate.py)."""
    assert const("DRIVE_TICK") == drive.DRIVE_TICK
    assert const("REENABLE") == drive.REENABLE
    assert const("NB") == len(can.BUSES)
    assert all(len(bus) == const("PER_BUS") for bus in can.BUSES)
    assert const("TICK") == 1 / FIRMWARE_HZ


def test_the_reply_time_is_the_firmwares_bit_for_bit(tmp_path):
    """FW_REPLY_C is a macro with arithmetic (const() reads numbers only): the header is compiled and its value compared exactly with
    hw/drive.py's REPLY_PROC, without fp contraction (the header's own rule)."""
    cc = shutil.which("cc")
    if cc is None:
        pytest.skip("no C compiler: the header's macros cannot be evaluated")
    src = tmp_path / "probe.c"
    src.write_text('#include <stdio.h>\n#include "fw_cfg.h"\n'
                   'int main(void) { printf("%.17g\\n", FW_REPLY_C); return 0; }\n')
    exe = tmp_path / "probe"
    subprocess.run([cc, "-ffp-contract=off", "-I", str(CORE), str(src), "-o", str(exe)], check=True, capture_output=True)
    got = float(subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout)
    assert got == drive.REPLY_PROC


def test_the_can_rate_is_the_models_and_the_firmware_types_it_once():
    """hw/can.py CAN_BIT_RATE owns the bit rate; the header's FW_CAN_RATE is its C copy and the driver and the port read that one
    (no 500000 literal left in firmware/g474/src: a second spelling would drift on its own)."""
    assert const("CAN_RATE") == can.CAN_BIT_RATE
    for f in sorted((CORE.parent / "src").glob("*.c")):
        assert not re.search(r"\b500000(?:\.0)?[uUlL]*\b", f.read_text()), f"{f.name} types the CAN bit rate as a literal: use FW_CAN_RATE"


def test_the_gear_ratio_is_the_rigs_and_the_firmwares_and_the_hosts():
    """The gearbox ratio has one owner, the rig (rig.json gearbox.ratio, built by twin/gearbox.py): the header's FW_RATIO (the core's
    copy, which the port cannot read at run time) and the host's RATIO are pinned to it, and every other copy in host/ reads the host's."""
    rig = json.loads(paths.rig_json().read_text())
    assert const("RATIO") == rig["gearbox"]["ratio"] == wiremsg.RATIO
