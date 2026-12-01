"""The host's copies of the firmware's numbers, pinned to firmware/g474/core/fw_cfg.h (the header's one reader: host/link/fwcfg.py).

A host module that keeps its own value must equal the header's; the firmware's refusals must quote the header's numbers, since
they are built from the macros (C preprocessing, so the test reads what the compiler sees)."""

import re
import shutil
import subprocess

import pytest

from host.base import currents
from host.link import linkio
from host.link.fwcfg import CFG, CORE, const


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
