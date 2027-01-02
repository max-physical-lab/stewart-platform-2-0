"""The boot-loop breaker's glue on the G474 (firmware/g474/core/fw_bootloop.c is unit-tested in firmware/g474/test/ut_bootloop.c; the port is not host-built, so this reads it): main() takes the
reset cause before the DFU check and hands it over, the check counts through fw_bootloop_next, the count is cleared once the main loop has run FW_BOOTLOOP_OK_S, BKP0R has
no other writer, and the drill (a fault before the USB is up) is in its own PlatformIO env and nowhere else, with an escape of its own (firmware/g474/core/fw_bootdrill.h: it stops faulting after
FW_BOOTDRILL_MAX boots, counted from the raw reset flags, so a failed breaker leaves a board the host can reach). Run on mutated copies of src/ too: each broken variant is red."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from tests.test_g474_halt import code, functions

SELECTED_BY = ("firmware/g474/*.[ch]",)

G474 = Path(__file__).resolve().parent.parent / "firmware" / "g474"


def outside_drill(text: str) -> bool:
    """True when the drill's escape (fw_bootdrill) appears on a line that is not inside an `#ifdef HAL_BOOT_DRILL` block (comments ignored)."""
    stack: list[bool] = []  # per open #if: is it the drill's
    for line in re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S).splitlines():
        word = line.strip()
        if re.match(r"#\s*if", word):
            stack.append(bool(re.match(r"#\s*ifdef\s+HAL_BOOT_DRILL\b", word)))
        elif re.match(r"#\s*endif", word) and stack:
            stack.pop()
        elif re.search(r"fw_bootdrill|FW_BOOTDRILL", line) and not any(stack):
            return True
    return False


def main_body(src: Path) -> str:
    return functions(code((src / "main.c").read_text())).get("main", "")


def breaker_findings(src: Path) -> list[str]:
    bad, main = [], main_body(src)
    order = [main.find(x) for x in ("hal_reset_cause()", "dfu_if_asked(reset)", "HAL_Init()")]
    if min(order) < 0 or order != sorted(order):
        bad.append(
            "main.c: the reset cause is not taken and handed to dfu_if_asked before HAL_Init (the check counts watchdog resets by it)"
        )
    if not re.search(r"HAL_GetTick\(\)\s*-\s*loop_t0\s*>=[^{]*FW_BOOTLOOP_OK_S[^}]*BKP0R\s*=\s*0", main, re.S):
        bad.append(
            "main.c: the boot-loop count is not cleared once the main loop has run FW_BOOTLOOP_OK_S (by the SysTick count)"
        )
    armed = r"fw_usb_deadman\(\(hal_reset_csr & RCC_CSR_BORRSTF\) != 0U,\s*\(hal_reset_csr & RCC_CSR_SFTRSTF\) != 0U,\s*\(SYSCFG->MEMRMP"
    fired = r"if \(deadman && !usb_seen && HAL_GetTick\(\) - loop_t0 >= BOARD_USB_DEADMAN_S \* 1000U\) dfu_enter\(\);"
    if not (re.search(armed, main) and re.search(r"usb_seen \|\| hal_usb_up\(\)", main) and re.search(fired, main)):
        bad.append(
            "main.c: the USB deadman is not wired: an image that never gets a USB host would stay, with no way to DFU but the button"
        )
    if re.search(r"hal_now\(|hal_ticks\w*\(", main[main.find("for (;;)") :]):
        bad.append(
            "main.c: the main loop reads the TIM2 time base (hal_now/hal_ticks): not re-entrant against the TIM2 interrupt, a spurious 429 s jump (#894)"
        )
    dfu = functions(code((src / "usb_link.c").read_text())).get("dfu_if_asked", "")
    if "fw_bootloop_next(" not in dfu or "0x1FFF0000" not in dfu:
        bad.append("usb_link.c: dfu_if_asked does not count the boot loop (fw_bootloop_next) and jump to the ROM")
    for path in sorted(src.glob("*.c")):
        if path.name not in ("usb_link.c", "main.c") and re.search(r"BKP0R\s*=[^=]", code(path.read_text())):
            bad.append(
                f"{path.name}: writes BKP0R (the DFU magic and the boot-loop count live there: usb_link.c, main.c only)"
            )
    return bad


def drill_findings(root: Path) -> list[str]:
    src, bad, main = root / "src", [], main_body(root / "src")
    drill = main.find("DRILL_FAULT()")
    if drill < 0 or "#ifdef HAL_BOOT_DRILL" not in (src / "main.c").read_text():
        bad.append("main.c: the drill (a trap behind HAL_BOOT_DRILL) is gone")
    elif drill > main.find("hal_usb_init()"):
        bad.append("main.c: the drill is not before hal_usb_init(): it must fault before the USB is up")
    elif not re.search(r"if\s*\(trap\)\s*DRILL_FAULT\(\)", main) or not re.search(
        r"fw_bootdrill_next\(DRILL_COUNT,\s*\(hal_reset_csr", main
    ):
        bad.append(
            "main.c: the drill does not fault only while its own count (DRILL_COUNT, fw_bootdrill_next, the raw flags hal_reset_csr) says so: a failed breaker would leave a loop"
        )
    clock = code((src / "hal_clock.c").read_text())
    if not re.search(r"hal_reset_csr = csr;\s*__HAL_RCC_CLEAR_RESET_FLAGS", clock):
        bad.append("hal_clock.c: the raw RCC->CSR is not kept before hal_reset_cause clears the flags")
    for path in sorted(src.glob("*.[ch]")) + sorted((root / "include").glob("*.h")):
        if outside_drill(path.read_text()):
            bad.append(
                f"{path.name}: the drill's escape is used outside #ifdef HAL_BOOT_DRILL (the production image must not carry it)"
            )
    return bad


def findings(root: Path) -> list[str]:
    return breaker_findings(root / "src") + drill_findings(root)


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
    assert (
        len(re.findall(r"-DHAL_BOOT_DRILL", ini)) == 3
    )  # the fault drill and the hang drill (=2), the gimbal's fault drill, nowhere else
    for name, value, base in (
        ("drg_st10_bootdrill", 1, "drg_st10"),
        ("drg_st10_bootdrill_hang", 2, "drg_st10"),
        ("canable2_bootdrill", 1, "canable2"),
    ):
        env = ini[ini.index(f"[env:{name}]") :].split("\n[", 1)[0]
        assert f"-DHAL_BOOT_DRILL={value}" in env and f"extends = env:{base}\n" in env


@pytest.mark.parametrize(
    "old, new", [("RCC_CSR_SFTRSTF) != 0U,", "0U) != 0U,"), ("* 1000U) dfu_enter();", "* 1000U) { }")]
)
def test_an_unwired_usb_deadman_is_caught(copy: Path, old: str, new: str) -> None:
    mutate(copy / "src" / "main.c", old, new)
    assert any("deadman" in f for f in findings(copy))


def test_a_dfu_check_that_does_not_count_is_caught(copy: Path) -> None:
    mutate(copy / "src" / "usb_link.c", "fw_bootloop_next(TAMP->BKP0R, cause, &loop)", "(loop = false, TAMP->BKP0R)")
    assert any("usb_link.c" in f for f in findings(copy))


def test_a_cause_read_after_the_check_is_caught(copy: Path) -> None:
    mutate(
        copy / "src" / "main.c",
        "    fw_reset reset = hal_reset_cause(); /* before",
        "    fw_reset reset = FW_RESET_POWER; /* before",
    )
    assert any("reset cause" in f for f in findings(copy))


def test_a_count_that_is_never_cleared_is_caught(copy: Path) -> None:
    mutate(copy / "src" / "main.c", "if (TAMP->BKP0R != 0) TAMP->BKP0R = 0;", "")
    assert any("cleared" in f for f in findings(copy))


def test_another_writer_of_the_register_is_caught(copy: Path) -> None:
    (copy / "src" / "hal_x.c").write_text("void f(void) {\n    TAMP->BKP0R = 1;\n}\n")
    assert any("hal_x.c" in f for f in findings(copy))


def test_a_drill_after_the_usb_init_is_caught(copy: Path) -> None:
    text = (copy / "src" / "main.c").read_text()
    start = text.index("#ifdef HAL_BOOT_DRILL\n    {")  # (the first #ifdef HAL_BOOT_DRILL is the include)
    drill = text[start : text.index("#endif", start) + 7]
    (copy / "src" / "main.c").write_text(
        text.replace(drill, "").replace("    hal_usb_init();\n", "    hal_usb_init();\n" + drill, 1)
    )
    assert any("before hal_usb_init" in f for f in findings(copy))


def test_a_drill_that_always_faults_is_caught(copy: Path) -> None:
    mutate(copy / "src" / "main.c", "if (trap) DRILL_FAULT();", "DRILL_FAULT();")
    assert any("own count" in f for f in findings(copy))


def test_a_drill_escape_that_reads_the_breakers_cause_is_caught(copy: Path) -> None:
    mutate(
        copy / "src" / "main.c",
        "(hal_reset_csr & (RCC_CSR_IWDGRSTF | RCC_CSR_WWDGRSTF)) != 0U",
        "reset == FW_RESET_WATCHDOG",
    )
    assert any("own count" in f for f in findings(copy))


def test_the_raw_flags_kept_after_they_are_cleared_are_caught(copy: Path) -> None:
    mutate(
        copy / "src" / "hal_clock.c",
        "    hal_reset_csr = csr;\n    __HAL_RCC_CLEAR_RESET_FLAGS();",
        "    __HAL_RCC_CLEAR_RESET_FLAGS();\n    hal_reset_csr = csr;",
    )
    assert any("raw RCC->CSR" in f for f in findings(copy))


def test_an_escape_in_the_production_image_is_caught(copy: Path) -> None:
    mutate(
        copy / "src" / "main.c",
        '#ifdef HAL_BOOT_DRILL\n#include "fw_bootdrill.h"\n',
        'int drill_leak = FW_BOOTDRILL_MAX;\n#ifdef HAL_BOOT_DRILL\n#include "fw_bootdrill.h"\n',
    )
    assert any("outside #ifdef HAL_BOOT_DRILL" in f for f in findings(copy))


def test_the_drills_wait_covers_the_measured_bench_run() -> None:
    """The bench runs of 2026-12-13 reached the ROM's DFU 35.63 s and 35.50 s after the drill image left DFU (issue #892: the ROM leaves the IWDG at /256, a 32.8 s dog, until hal_halt.c writes the period): the wait is at least twice that."""
    script = (G474 / "bootdrill.sh").read_text()
    wait = re.search(r"DFU_S=\$\{DFU_S:-(\d+)\}", script)
    assert wait and int(wait.group(1)) >= 2 * 35.63


def test_a_main_loop_that_reads_the_time_base_is_caught(copy: Path) -> None:
    mutate(
        copy / "src" / "main.c",
        "HAL_GetTick() - loop_t0 >= (uint32_t)(FW_BOOTLOOP_OK_S * 1000.0)",
        "hal_now() >= FW_BOOTLOOP_OK_S",
    )
    assert any("not re-entrant" in f or "SysTick" in f for f in findings(copy))
