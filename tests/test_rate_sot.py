"""The 800 Hz tick is one fact written in several places (the host's RATE, the F5 timer, the emulator's stream, the G474's FW_TICK):
they must agree, or sim, emulator and machine run at different rates. UNLOCKED_EVERY has a copy in the firmware too."""

import re
from pathlib import Path

import pytest

from host import fwsend
from host.emu import rig as emu_rig
from host.rate import RATE

ROOT = Path(__file__).resolve().parents[1]
FW_CFG = (ROOT / "firmware/g474/core/fw_cfg.h").read_text()


def _fw(name: str) -> str:
    m = re.search(rf"#define {name}\s+(.+?)\s*(?:/\*|$)", FW_CFG, re.M)
    assert m, f"{name} not found in fw_cfg.h"
    return m.group(1).strip()


def test_the_host_rate_is_the_f5_timers_and_the_firmwares() -> None:
    assert fwsend.TICK == pytest.approx(1 / RATE)
    num, den = re.fullmatch(r"\(([\d.]+) / ([\d.]+)\)", _fw("FW_TICK")).groups()  # "(1.0 / 800)"
    assert float(num) / float(den) == pytest.approx(1 / RATE)


def test_the_emulators_stream_is_the_host_rate() -> None:
    assert emu_rig.STREAM == pytest.approx(1 / RATE)


def test_the_unlocked_f5_cadence_is_the_same_in_host_and_firmware() -> None:
    assert int(_fw("FW_UNLOCKED_EVERY")) == fwsend.UNLOCKED_EVERY
