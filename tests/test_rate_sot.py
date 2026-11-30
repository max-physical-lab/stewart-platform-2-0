"""The 800 Hz tick is one fact written in several places (the host's RATE, the F5 timer, the emulator's stream, the G474's FW_TICK):
they must agree, or sim, emulator and machine run at different rates."""

import re
from pathlib import Path

import pytest

from host.emu import board as emu_board
from host.rate import RATE

ROOT = Path(__file__).resolve().parents[1]
FW_CFG = (ROOT / "firmware/g474/core/fw_cfg.h").read_text()


def _fw(name: str) -> str:
    m = re.search(rf"#define {name}\s+(.+?)\s*(?:/\*|$)", FW_CFG, re.M)
    assert m, f"{name} not found in fw_cfg.h"
    return m.group(1).strip()


def test_the_host_rate_is_the_f5_timers_and_the_firmwares() -> None:
    m = re.fullmatch(r"\(([\d.]+) / ([\d.]+)\)", _fw("FW_TICK"))  # "(1.0 / 800)"
    assert m
    num, den = m.groups()
    assert float(num) / float(den) == pytest.approx(1 / RATE)


def test_the_emulators_stream_is_the_host_rate() -> None:
    assert emu_board.STREAM == pytest.approx(1 / RATE)

