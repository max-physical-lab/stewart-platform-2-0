"""The boot-loop breaker's glue on the G474 (firmware/g474/core/fw_bootloop.c is unit-tested in firmware/g474/test/ut_bootloop.c; the port is not host-built, so this reads it): main() takes the
reset cause before the DFU check and hands it over, the check counts through fw_bootloop_next, the count is cleared once the main loop has run FW_BOOTLOOP_OK_S, BKP0R has
no other writer, and the drill (a fault before the USB is up) is in its own PlatformIO env and nowhere else. Run on mutated copies of src/ too: each broken variant is red."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from tests.test_g474_halt import code, functions

G474 = Path(__file__).resolve().parent.parent / "firmware" / "g474"


def findings(root: Path) -> list[str]:
    src, bad = root / "src", []
    main = functions(code((src / "main.c").read_text())).get("main", "")
    order = [main.find(x) for x in ("hal_reset_cause()", "dfu_if_asked(reset)", "HAL_Init()")]
    if min(order) < 0 or order != sorted(order):
        bad.append("main.c: the reset cause is not taken and handed to dfu_if_asked before HAL_Init (the check counts watchdog resets by it)")
    if not re.search(r"hal_now\(\)\s*>=\s*FW_BOOTLOOP_OK_S[^}]*BKP0R\s*=\s*0", main, re.S):
        bad.append("main.c: the boot-loop count is not cleared once the main loop has run FW_BOOTLOOP_OK_S")
    dfu = functions(code((src / "usb_link.c").read_text())).get("dfu_if_asked", "")
    if "fw_bootloop_next(" not in dfu or "0x1FFF0000" not in dfu:
        bad.append("usb_link.c: dfu_if_asked does not count the boot loop (fw_bootloop_next) and jump to the ROM")
    for path in sorted(src.glob("*.c")):
        if path.name not in ("usb_link.c", "main.c") and re.search(r"BKP0R\s*=[^=]", code(path.read_text())):
            bad.append(f"{path.name}: writes BKP0R (the DFU magic and the boot-loop count live there: usb_link.c, main.c only)")
    drill = main.find("__builtin_trap()")
    if drill < 0 or "#ifdef HAL_BOOT_DRILL" not in (src / "main.c").read_text():
        bad.append("main.c: the drill (a trap behind HAL_BOOT_DRILL) is gone")
    elif drill > main.find("hal_usb_init()"):
        bad.append("main.c: the drill is not before hal_usb_init(): it must fault before the USB is up")
    return bad


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    shutil.copytree(G474, tmp_path / "g474", ignore=shutil.ignore_patterns(".pio", "build*", "*.map"))
    return tmp_path / "g474"


def mutate(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"{path.name}: the mutation's site moved: {old!r}"
    path.write_text(text.replace(old, new, 1))


def test_the_port_glue_is_in_place() -> None:
    assert findings(G474) == []


def test_the_drill_is_only_in_its_own_env() -> None:
    ini = (G474 / "platformio.ini").read_text()
    assert len(re.findall(r"-DHAL_BOOT_DRILL", ini)) == 1
    env = ini[ini.index("[env:drg_st10_bootdrill]") :].split("\n[", 1)[0]
    assert "-DHAL_BOOT_DRILL=1" in env and "extends = env:drg_st10\n" in env


def test_a_dfu_check_that_does_not_count_is_caught(copy: Path) -> None:
    mutate(copy / "src" / "usb_link.c", "fw_bootloop_next(TAMP->BKP0R, cause, &loop)", "(loop = false, TAMP->BKP0R)")
    assert any("usb_link.c" in f for f in findings(copy))


def test_a_cause_read_after_the_check_is_caught(copy: Path) -> None:
    mutate(copy / "src" / "main.c", "    fw_reset reset = hal_reset_cause(); /* before", "    fw_reset reset = FW_RESET_POWER; /* before")
    assert any("reset cause" in f for f in findings(copy))


def test_a_count_that_is_never_cleared_is_caught(copy: Path) -> None:
    mutate(copy / "src" / "main.c", "if (TAMP->BKP0R != 0) TAMP->BKP0R = 0;", "")
    assert any("cleared" in f for f in findings(copy))


def test_another_writer_of_the_register_is_caught(copy: Path) -> None:
    (copy / "src" / "hal_x.c").write_text("void f(void) {\n    TAMP->BKP0R = 1;\n}\n")
    assert any("hal_x.c" in f for f in findings(copy))


def test_a_drill_after_the_usb_init_is_caught(copy: Path) -> None:
    text = (copy / "src" / "main.c").read_text()
    drill = text[text.index("#ifdef HAL_BOOT_DRILL") : text.index("#endif", text.index("#ifdef HAL_BOOT_DRILL")) + 7]
    (copy / "src" / "main.c").write_text(text.replace(drill, "").replace("    hal_usb_init();\n", "    hal_usb_init();\n" + drill, 1))
    assert any("before hal_usb_init" in f for f in findings(copy))
