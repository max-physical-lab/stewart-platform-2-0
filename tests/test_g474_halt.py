"""#651, #808: no halt of the G474 firmware waits for a person. A spin that runs before the IWDG does (hal_stall.c watchdog_init) is a chip dead until a power
cycle; the one halt is firmware/g474/src/hal_halt.c, which starts the IWDG first (its start key is unit-tested: firmware/g474/test/ut_halt_hal.c).

The guard reads function by function: a spin (`for (;;)`, `while (1)`) is allowed in exactly three places, each named with its function (the halt itself, the main loop
after watchdog_init, the HNG drill of a test build), and the fault handler (hard_fault_c) must end in hal_halt() instead of a spin of its own (it runs before
watchdog_init too: the clock, CAN, USB and AUX inits are ahead of it in main). The init failures (hal_clock.c, hal_can.c) must each call fail(). Every check is
run on a mutated copy of src/ in the last tests: the guard goes red on each of the broken variants."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

SELECTED_BY = ("firmware/g474/src/*.c",)

SRC = Path(__file__).resolve().parent.parent / "firmware" / "g474" / "src"
SPIN = re.compile(r"\bfor\s*\(\s*;\s*;\s*\)|\bwhile\s*\(\s*(?:1|true)\s*\)")
ALLOWED = {  # (file, function): why a spin is fine there
    ("hal_halt.c", "hal_halt"): "the halt itself: the IWDG is started in the line before",
    ("main.c", "main"): "the main loop, after watchdog_init() (checked below)",
    ("usb_link.c", "watch_prof"): "the HNG drill (a test build)",
}
FUNCTION = re.compile(r"^[A-Za-z_][^\n;{}()]*?\b(\w+)\s*\([^;{}]*\)\s*\{", re.M)
CHECKED_INITS = ("hal_clock.c", "hal_can.c")  # each of their refusals ends in fail() -> hal_halt()


def code(text: str) -> str:
    """The text without comments and string/char literals (same offsets are not kept: a reading of the code only)."""
    text = re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.S)
    return re.sub(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", '""', text)


def functions(text: str) -> dict[str, str]:
    """name -> body of each top-level function in `code(text)`."""
    out: dict[str, str] = {}
    for m in FUNCTION.finditer(text):
        depth, i = 1, m.end()
        while depth and i < len(text):
            depth += (text[i] == "{") - (text[i] == "}")
            i += 1
        out[m.group(1)] = text[m.end() : i - 1]
    return out


def spin_findings(src: Path) -> list[str]:
    bad: list[str] = []
    for path in sorted(src.glob("*.c")):
        for name, body in functions(code(path.read_text())).items():
            if not SPIN.search(body):
                continue
            if (path.name, name) not in ALLOWED:
                bad.append(
                    f"{path.name}:{name}: a spin that waits for a person; end in hal_halt() (hal_halt.c) so the IWDG resets the chip"
                )
            elif path.name == "main.c" and ((dog := body.find("watchdog_init();")) < 0 or SPIN.search(body[:dog])):
                bad.append("main.c:main: a spin before watchdog_init(): the chip waits for a person there")
    return bad


def fault_findings(src: Path) -> list[str]:
    body = functions(code((src / "hal_stall.c").read_text())).get("hard_fault_c")
    if body is not None and re.search(r"\bhal_halt\s*\(\s*\)\s*;\s*$", body):
        return []
    return [
        "hal_stall.c:hard_fault_c does not end in hal_halt(): a fault before watchdog_init spins with no watchdog (#808)"
    ]


def init_findings(src: Path, name: str) -> list[str]:
    text = code((src / name).read_text())
    bad: list[str] = []
    if not re.search(r"static void fail\(void\)\s*\{\s*hal_halt\(\);\s*\}", text):
        bad.append(f"{name}: fail() is not hal_halt()")
    if not re.search(r"\bfail\(\);", text):
        bad.append(f"{name}: no init refusal calls fail()")
    for fn, body in functions(
        text
    ).items():  # (the init functions: those that call fail(); a tx path's `!= HAL_OK` is its own business)
        checks = len(re.findall(r"!=\s*HAL_OK\s*\)|!fw_bittime_choose\(", body))
        calls = len(re.findall(r"\bfail\(\);", body))
        if calls and calls < checks:
            bad.append(f"{name}:{fn}: {checks} refusals checked but only {calls} fail() calls: a refusal that goes on")
    return bad


def findings(src: Path) -> list[str]:
    return spin_findings(src) + fault_findings(src) + [f for name in CHECKED_INITS for f in init_findings(src, name)]


def test_no_halt_waits_for_a_person() -> None:
    assert findings(SRC) == []


# ---- the guard on broken copies of src/ (it goes red on each) ----


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    dst = tmp_path / "src"
    shutil.copytree(SRC, dst)
    return dst


def mutate(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"{path.name}: the mutation's site moved: {old!r}"
    path.write_text(text.replace(old, new, 1))


def test_the_copy_is_clean(copy: Path) -> None:
    assert findings(copy) == []


def test_a_fault_handler_that_spins_is_caught(copy: Path) -> None:  # the state before #808
    mutate(
        copy / "hal_stall.c",
        "    hal_halt();\n}\n\n__attribute__((naked)) void HardFault_Handler",
        "    __disable_irq();\n    for (;;) {\n    }\n}\n\n__attribute__((naked)) void HardFault_Handler",
    )
    assert any("hard_fault_c" in f for f in findings(copy))


def test_a_fault_handler_that_returns_is_caught(copy: Path) -> None:
    mutate(
        copy / "hal_stall.c",
        "    hal_halt();\n}\n\n__attribute__((naked)) void HardFault_Handler",
        "}\n\n__attribute__((naked)) void HardFault_Handler",
    )
    assert any("hard_fault_c" in f for f in findings(copy))


@pytest.mark.parametrize("spin", ["for (;;) {\n    }", "while (1) {\n    }", "while(true){}"])
def test_a_spin_before_the_dog_in_main_is_caught(copy: Path, spin: str) -> None:
    mutate(
        copy / "main.c",
        "    hal_aux_init();\n    watchdog_init();",
        f"    hal_aux_init();\n    {spin}\n    watchdog_init();",
    )
    assert any("before watchdog_init" in f for f in findings(copy))


def test_a_spin_in_another_function_of_a_file_that_may_spin_is_caught(copy: Path) -> None:
    mutate(
        copy / "main.c", "int main(void) {", "static void stuck(void) {\n    for (;;) {\n    }\n}\n\nint main(void) {"
    )
    assert any("main.c:stuck" in f for f in findings(copy))


def test_a_new_file_with_a_spin_is_caught(copy: Path) -> None:
    (copy / "hal_new.c").write_text("void init(void) {\n    while (1) {\n    }\n}\n")
    assert any("hal_new.c:init" in f for f in findings(copy))


def test_an_init_refusal_that_goes_on_is_caught(
    copy: Path,
) -> None:  # the call replaced by nothing (the guard once only read the definition of fail)
    mutate(copy / "hal_clock.c", "RCC_OscConfig(&osc) != HAL_OK) fail();", "RCC_OscConfig(&osc) != HAL_OK) {}")
    assert any("hal_clock.c" in f for f in findings(copy))


def test_a_fail_that_is_not_the_dog_is_caught(copy: Path) -> None:
    mutate(copy / "hal_can.c", "static void fail(void) { hal_halt(); }", "static void fail(void) {}")
    assert any("hal_can.c" in f for f in findings(copy))


KEYS = ("KR = 0xCCCCU", "KR = 0x5555U", "PR = pr", "dog_wait(1U)", "RLR = 0xFFFU", "dog_wait(2U)", "KR = 0xAAAAU")


def _dog(src: Path) -> str:
    return functions(code((src / "hal_halt.c").read_text())).get("dog_start", "")


def _wrapper(src: Path, name: str) -> str:
    return functions(code((src / "hal_halt.c").read_text())).get(name, "")


def test_the_halt_writes_the_dogs_period_before_it_starts_it() -> None:
    """#892: the ROM's DFU leaves the IWDG at /256 (a 32.8 s dog) and running; arming it with the start key alone gave a 35.5 s boot loop, and writing PR and RLR back to back ahead of the start key 35.95 s (bench 2026-12-13: the ROM's dog kept /256).
    The keys go in the order that held in watchdog_init: 0xCCCC (start), 0x5555 (unlock), PR and its flag's wait, RLR and its flag's wait, 0xAAAA (reload), in a bounded retry until both read back. The halt's dog is /4 (512 ms), the inits' dog (#834) /64 (8.2 s)."""
    dog = _dog(SRC)
    order = [dog.find(x) for x in KEYS]
    assert min(order) >= 0 and order == sorted(order)
    assert re.search(r"dog_start\(\s*0U\s*\)", _wrapper(SRC, "hal_dog_arm"))
    assert re.search(r"dog_start\(\s*4U\s*\)", _wrapper(SRC, "hal_dog_boot"))


@pytest.mark.parametrize(
    "old,new",
    [
        ("IWDG->PR = pr;", ""),
        ("IWDG->KR = 0xAAAAU;", ""),
        ("IWDG->KR = 0x5555U;", ""),
        ("        dog_wait(1U); /* PVU */\n", ""),
    ],
)
def test_a_halt_that_leaves_the_dogs_period_alone_is_caught(copy: Path, old: str, new: str) -> None:
    mutate(copy / "hal_halt.c", old, new)
    order = [_dog(copy).find(x) for x in KEYS]
    assert min(order) < 0


@pytest.mark.parametrize("old,new", [("dog_start(4U)", "dog_start(0U)"), ("dog_start(0U)", "dog_start(4U)")])
def test_a_dog_with_the_wrong_period_is_caught(copy: Path, old: str, new: str) -> None:
    """The inits' dog at 512 ms would reset a healthy slow boot (a boot loop the breaker would send to DFU); the halt's at 8.2 s would make a failed init wait 16 times longer."""
    mutate(copy / "hal_halt.c", old, new)
    assert not (
        re.search(r"dog_start\(\s*0U\s*\)", _wrapper(copy, "hal_dog_arm"))
        and re.search(r"dog_start\(\s*4U\s*\)", _wrapper(copy, "hal_dog_boot"))
    )


def boot_dog_findings(src: Path) -> list[str]:
    """#834: the inits run under a dog: main starts it right after the DFU check (the ROM cannot run under one) and before the first init."""
    body = functions(code((src / "main.c").read_text())).get("main", "")
    at = [body.find(x) for x in ("dfu_if_asked(reset);", "hal_dog_boot();", "HAL_Init();", "hal_clock_init();")]
    if min(at) < 0 or at != sorted(at):
        return [
            "main.c:main: hal_dog_boot() is not between dfu_if_asked() and the first init (#834): a hang there is a dead board"
        ]
    return []


def test_the_inits_run_under_a_dog() -> None:
    assert boot_dog_findings(SRC) == []


@pytest.mark.parametrize(
    "old,new",
    [
        ("    hal_dog_boot();", ""),  # no dog for the inits: the state before #834
        ("    hal_dog_boot();", "    HAL_Init();\n    hal_dog_boot();"),  # after the first init
    ],
)
def test_inits_without_the_boot_dog_are_caught(copy: Path, old: str, new: str) -> None:
    mutate(copy / "main.c", old, new)
    assert boot_dog_findings(copy)


def test_the_boot_dog_before_the_dfu_check_is_caught(copy: Path) -> None:
    """The ROM's DFU bootloader cannot run under a started IWDG (it cannot be stopped): the dog must come after dfu_if_asked."""
    mutate(copy / "main.c", "    dfu_if_asked(reset);", "    hal_dog_boot();\n    dfu_if_asked(reset);")
    assert boot_dog_findings(copy)
