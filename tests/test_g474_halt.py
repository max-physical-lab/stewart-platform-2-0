"""#651: no init-time halt of the G474 firmware waits for a person. A spin before the IWDG runs (hal_stall.c watchdog_init) is a chip dead until a power cycle; the
one halt is firmware/g474/src/hal_halt.c, which starts the IWDG first (its start key is unit-tested: firmware/g474/test/ut_halt_hal.c)."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "firmware" / "g474" / "src"
SPIN = re.compile(r"for\s*\(\s*;\s*;\s*\)")
RUNNING_DOG = {
    "hal_halt.c": "the halt itself",
    "hal_stall.c": "hard_fault_c: the dog is running by then and its note says so",
    "main.c": "the main loop",
    "usb_link.c": "the HNG drill (a test build)",
}


def test_no_init_halt_spins_without_the_dog():
    spinners = {p.name for p in SRC.glob("*.c") if SPIN.search(p.read_text())}
    assert spinners <= set(RUNNING_DOG), (
        f"{sorted(spinners - set(RUNNING_DOG))}: a spin that waits for a person; call hal_halt() (hal_halt.c) so the IWDG resets the chip"
    )


def test_the_clock_and_can_inits_halt_through_the_dog():
    for name in ("hal_clock.c", "hal_can.c"):
        text = (SRC / name).read_text()
        assert "static void fail(void) { hal_halt(); }" in text, name
