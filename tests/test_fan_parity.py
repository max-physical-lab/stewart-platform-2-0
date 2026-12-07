"""The emulated ESP's fan words are the firmware's: firmware/esp32c3-link/src/fanline.h compiled and driven line by line beside host/emu/espfan.py
(the sim answers as the board does, kick and wrap and the refusals included)."""

import shutil
import subprocess
from pathlib import Path

import pytest

from host.emu.espfan import EspFan

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware" / "esp32c3-link"
SCRIPT = [
    (5, "fan"),
    (100, "fan 130"),
    (1099, "fan"),
    (1100, "fan"),
    (2000, "fan 120"),
    (3000, "fan 0"),
    (3001, "fan 160"),
    (4000, "fan 0"),
    (4001, "fan 110"),
    (4500, "fan 0"),
    (4600, "fan 2000"),
    (4601, "fan -1"),
    (4602, "fan x"),
    (4603, "fan 5 6"),
    (4604, "fan "),
    (4605, "fan  70"),
    (4606, "fan +9"),
    (4607, "fans"),
    (4608, "imu"),
    (4609, "fan 1000"),
    (4610, "fan 1001"),
    (4611, "fan 0"),
    (0xFFFFFF00, "fan 120"),
    (0xFFFFFFFF, "fan"),
    (0xFFFFFF00 + 1000, "fan"),
    (0xFFFFFF00 + 1000, "fan 0"),
    (0xFFFFFF00 + 1001, "fan 150"),
    (3, "fan"),
]  # the last rows: a kick begun just before the ms clock wraps, and a clock that goes back (a reboot)


@pytest.mark.skipif(shutil.which("cc") is None, reason="no C compiler")
def test_the_emulated_fan_says_what_the_firmware_says(tmp_path):
    exe = tmp_path / "fan_drive"
    subprocess.run(
        ["cc", "-std=c99", "-Wall", "-Wextra", "-Werror", f"-I{FIRMWARE / 'src'}", "-o", str(exe), str(FIRMWARE / "test" / "fan_drive.c")], check=True
    )
    ran = subprocess.run([str(exe)], input="".join(f"{t} {c}\n" for t, c in SCRIPT), capture_output=True, text=True, check=True).stdout.splitlines()
    py = EspFan()
    want = [py.line(c, t) or "-" for t, c in SCRIPT]
    assert ran == want, [(s, a, b) for s, a, b in zip(SCRIPT, ran, want, strict=True) if a != b]
