"""The host's copies of the firmware's numbers, pinned to firmware/g474/core/fw_cfg.h (the header's one reader: hwc/motor/fwcfg.py).

A host module that keeps its own value must equal the header's; the firmware's refusals must quote the header's numbers, since
they are built from the macros (C preprocessing, so the test reads what the compiler sees)."""

import re
import shutil
import subprocess


from core import paths
from tests import built
from hwc.motor import currents
from hwc.motor.rate import FIRMWARE_HZ
from hwc.motor import linkvocab as wiremsg
from hwc.motor.fwcfg import CORE
from host.base.machines import const
from host.safety import accel
from hw.supply import BUSES
from hwc.motor.emu import can, drive
from source.provenance import strip_c
from host.base.machines import RATIO

SELECTED_BY = ("firmware/g474/*.[ch]",)

# a C numeric literal (decimal with exponent and suffixes, or hex), as it is spelled in source
_C_NUMBER = re.compile(r"\b(?:0[xX][0-9a-fA-F]+[uUlL]*|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[fFuUlL]*)\b")


def _c_value(tok: str) -> float:
    if tok[:2] in ("0x", "0X"):
        return int(tok.rstrip("uUlL"), 16)
    return float(tok.rstrip("uUlLfF"))


def _spellings_of(value, src: str) -> list[str]:
    """Each numeric literal of C source `src` (comments out) whose value is `value`, however it is spelled (500000, 500e3, 5e5, 0x7A120)."""
    return [tok for tok in _C_NUMBER.findall(strip_c(src)) if _c_value(tok) == value]


def test_the_crank_accel_cap_is_the_hosts_a_lim():
    """host/safety/accel.py A_LIM owns the crank acceleration cap; the header's FW_ACCEL_LIM must equal it."""
    assert const("ACCEL_LIM") == accel.A_LIM


def test_the_working_current_bounds_are_the_firmwares():
    """hwc/motor/currents.py is the owner of the bounds (its docstring forbids imports); the header's FW_CURRENT_MA_* must equal them."""
    assert const("CURRENT_MA_MIN") == currents.CURRENT_MIN
    assert const("CURRENT_MA_MAX") == currents.CURRENT_MAX
    assert const("CURRENT_MA_DEFAULT") == currents.CURRENT_DEFAULT


def test_the_firmware_refusals_quote_the_header_numbers():
    """fw_config.c builds its refusals from FW_MAX_TURNS and FW_CURRENT_MA_* (FW_STR): the preprocessed text must carry the same numbers."""
    cc = shutil.which("cc")
    assert cc is not None, (
        "no C compiler: install the Xcode command line tools (xcode-select --install); the refusals' text is preprocessed with it"
    )
    out = subprocess.run(
        [cc, "-E", "-P", "-I", str(CORE), "-I", str(paths.FW_G474 / "machines" / "stewart"), str(CORE / "fw_config.c")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    messages = {
        "".join(re.findall(r'"([^"]*)"', args)) for args in re.findall(r'refuse\(f, ((?:"[^"\n]*"\s*)+)\)', out)
    }
    turns, lo, hi = int(const("MAX_TURNS")), int(const("CURRENT_MA_MIN")), int(const("CURRENT_MA_MAX"))
    assert f"a turn count is within +-{turns}" in messages
    assert f"origin: a turn count is within +-{turns}" in messages
    assert f"q_ref is finite and within +-{turns} turns" in messages
    assert f"a working current is within {lo}-{hi} mA" in messages


def test_the_drive_and_bus_timings_are_the_firmwares():
    """hwc/motor/emu/drive.py and hwc/motor/emu/can.py own the drive's and the buses' numbers (the Python model); the header's copies must equal them, and the
    firmware's tick must be the host's FIRMWARE_HZ (hwc/motor/rate.py)."""
    assert const("DRIVE_TICK") == drive.DRIVE_TICK
    assert const("REENABLE") == drive.REENABLE
    assert const("NB") == len(BUSES)
    assert all(len(bus) == const("PER_BUS") for bus in BUSES)
    assert const("TICK") == 1 / FIRMWARE_HZ


def test_the_reply_time_is_the_firmwares_bit_for_bit(tmp_path):
    """FW_REPLY_C is a macro with arithmetic (const() reads numbers only): the header is compiled and its value compared exactly with
    hwc/motor/emu/drive.py's REPLY_PROC, without fp contraction (the header's own rule)."""
    cc = shutil.which("cc")
    assert cc is not None, (
        "no C compiler: install the Xcode command line tools (xcode-select --install); the header's macros are evaluated with it"
    )
    src = tmp_path / "probe.c"
    src.write_text(
        '#include <stdio.h>\n#include "fw_cfg.h"\nint main(void) { printf("%.17g\\n", FW_REPLY_C); return 0; }\n'
    )
    exe = tmp_path / "probe"
    subprocess.run(
        [
            cc,
            "-ffp-contract=off",
            "-I",
            str(CORE),
            "-I",
            str(paths.FW_G474 / "machines" / "stewart"),
            str(src),
            "-o",
            str(exe),
        ],
        check=True,
        capture_output=True,
    )
    got = float(subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout)
    assert got == drive.REPLY_PROC


def test_the_can_rate_is_the_models_and_the_firmware_types_it_once():
    """hwc/motor/emu/can.py CAN_BIT_RATE owns the bit rate; the header's FW_CAN_RATE is its C copy and the driver and the port read that one
    (no 500000 literal left in firmware/g474/src: a second spelling would drift on its own)."""
    assert const("CAN_RATE") == can.CAN_BIT_RATE
    for f in sorted((paths.FW_G474 / "src").glob("*.[ch]")):
        assert not _spellings_of(can.CAN_BIT_RATE, f.read_text()), (
            f"{f.name} types the CAN bit rate as a literal: use FW_CAN_RATE"
        )


def test_the_can_rate_guard_sees_every_spelling_of_the_rate():
    """The guard matches the value, not one spelling: 500e3, 500000.0f, 5e5 and hex are the same rate to the compiler."""
    assert _spellings_of(500_000, "x = 500e3; y = 500000.0f; z = 0x7A120; w = 5e5; // 500000 in a comment") == [
        "500e3",
        "500000.0f",
        "0x7A120",
        "5e5",
    ]


def test_the_gear_ratio_is_the_rigs_and_the_firmwares_and_the_hosts():
    """The gearbox ratio has one owner, the rig (rig JSON gearbox.ratio, built by twin/gearbox.py): the header's FW_RATIO (the core's
    copy, which the port cannot read at run time) and the host's RATIO are pinned to it, and every other copy in host/ reads the host's."""
    rig = built.rig()
    assert const("RATIO") == rig["gearbox"]["ratio"] == RATIO


def test_the_whole_turn_refusal_fraction_is_the_firmwares_and_the_hosts_continuity_constant():
    """The refusal limit (a residue more than this fraction of a turn from the reference: fw_turn_pick) has one owner, the firmware. Host
    continuity (host/safety/continuity.py AMBIGUOUS) must equal it. The #define is found wherever the firmware keeps it (header or source):
    exactly one, so a move cannot leave two copies that drift apart."""
    from host.safety import continuity

    hits = []
    for f in [*CORE.glob("*.h"), *CORE.glob("*.c")]:
        for m in re.finditer(r"#define\s+(?:FW_)?AMBIGUOUS\s+([0-9.]+)", strip_c(f.read_text())):
            hits.append((f.name, float(m.group(1))))
    assert len(hits) == 1, f"the firmware must define AMBIGUOUS once: {hits}"
    assert hits[0][1] == continuity.AMBIGUOUS, (
        f"{hits[0][0]} says {hits[0][1]}, host continuity says {continuity.AMBIGUOUS}"
    )


# ---- the cooling fan on PC7 (firmware/g474/core/fw_fan.c, firmware/g474/src/hal_pwm.c): the pin and the timer are its alone; TIM2 (the clock) and TIM3 (the FDCAN timestamp counter) are untouched ----
SRC = paths.FW_G474 / "src"
BOARD = paths.FW_G474 / "machines" / "stewart" / "board.h"


def _src(name: str) -> str:
    return strip_c((SRC / name).read_text())


def test_the_fans_window_and_kick_are_the_measured_ones():
    """The operator's 2026-11-14 measurement (commit 2937c4f0a): it runs on 11-18 % duty, and a start under 16 % kicks at 16 % for 1 s."""
    assert (
        const("FAN_PM_LO"),
        const("FAN_PM_HI"),
        const("FAN_KICK_PM"),
        const("FAN_KICK_S"),
        const("FAN_LEVEL_MAX"),
    ) == (110, 180, 160, 1.0, 1000)
    assert wiremsg.FAN_LEVEL_MAX == const("FAN_LEVEL_MAX")


def test_the_fan_is_pc7_on_tim8_ch2_at_25_khz_and_no_other_part_has_that_pin_or_timer():
    """DS12288 Rev 6 Table 13, row PC7: AF2 TIM3_CH2, AF4 TIM8_CH2. TIM3 is the FDCAN timestamp counter (a 25 kHz period would wrap it every 40 us), so the fan is TIM8."""
    board = strip_c(BOARD.read_text())
    defs = dict(re.findall(r"#define (BOARD_FAN_\w+)\s+(.+)", board))
    assert (defs["BOARD_FAN_PORT"], defs["BOARD_FAN_PIN"], defs["BOARD_FAN_AF"], defs["BOARD_FAN_TIM"]) == (
        "GPIOC",
        "GPIO_PIN_7",
        "GPIO_AF4_TIM8",
        "TIM8",
    )
    sysclk, hz = (int(re.findall(rf"#define {n}\s+(\d+)", board)[0]) for n in ("BOARD_SYSCLK_HZ", "BOARD_FAN_PWM_HZ"))
    assert (
        hz == 25000 and sysclk % hz == 0 and sysclk // hz - 1 <= 0xFFFF
    )  # an exact period, which TIM8's 16-bit ARR holds
    for f in sorted(SRC.glob("*.[ch]")) + [BOARD]:  # nobody else names the pin or the timer
        code = strip_c(f.read_text())
        if f.name != "hal_pwm.c" and f != BOARD:
            assert not re.search(r"\bTIM8\b|GPIO_PIN_7\b|BOARD_FAN", code), f"{f.name} touches the fan's pin or timer"
    assert len(re.findall(r"GPIO_PIN_7\b", board)) == 1 and not re.search(
        r"\bTIM8\b", board.replace("BOARD_FAN_TIM TIM8", "")
    )


def test_the_lamp_is_pe3_on_tim20_ch2_and_no_other_part_has_that_pin_or_timer():
    """ST STM32_open_pin_data, STM32G474V(B-C-E)Tx: PE3 is TIM20_CH2 (AF6). PE4 (the motor supply's gate) shares the port, not the pin."""
    board = strip_c(BOARD.read_text())
    defs = dict(re.findall(r"#define (BOARD_LIGHT_\w+)\s+(.+)", board))
    assert (defs["BOARD_LIGHT_PORT"], defs["BOARD_LIGHT_PIN"], defs["BOARD_LIGHT_AF"], defs["BOARD_LIGHT_TIM"]) == (
        "GPIOE",
        "GPIO_PIN_3",
        "GPIO_AF6_TIM20",
        "TIM20",
    )
    for f in sorted(SRC.glob("*.[ch]")) + [BOARD]:
        if f.name != "hal_pwm.c" and f != BOARD:
            assert not re.search(r"\bTIM20\b|GPIOE\W+GPIO_PIN_3\b|BOARD_LIGHT", strip_c(f.read_text())), (
                f"{f.name} touches the lamp's pin or timer"
            )


def test_the_fan_driver_never_names_tim2_or_tim3_and_the_timestamp_counter_is_as_it_was():
    """TIM2 is the core's clock and TIM3 counts the same ticks as a free-running 16-bit counter that the FDCAN stamps frames with (hal_ts_to_s reads it): the fan driver has no
    reference to either, and the lines that set TIM3 up are the ones that were (firmware/g474/test/ut_pwm_hal.c runs the driver against mock registers and checks both blocks byte for byte)."""
    fan = _src("hal_pwm.c")
    assert not re.search(r"\bTIM[23]\b", fan)  # (comments are stripped: they say why)
    time = _src("hal_time.c")
    for line in (
        "TIM3->PSC = psc;",
        "TIM3->ARR = 0xFFFFU;",
        "TIM3->EGR = TIM_EGR_UG;",
        "TIM3->CR1 |= TIM_CR1_CEN;",
        "__HAL_RCC_TIM3_CLK_ENABLE();",
    ):
        assert line in time, f"hal_time.c lost {line}: TIM3's timestamp setup changed"
    can = _src("hal_can.c")
    assert (
        "HAL_FDCAN_ConfigTimestampCounter(h, FDCAN_TIMESTAMP_PRESC_1)" in can
        and "HAL_FDCAN_EnableTimestampCounter(h, FDCAN_TIMESTAMP_EXTERNAL)" in can
    )
    for f in sorted(SRC.glob("*.c")):  # and no other file writes a TIM3 register
        if f.name != "hal_time.c":
            assert not re.search(r"\bTIM3->", _src(f.name)), f"{f.name} writes TIM3"


def _norm(text: str) -> str:
    return " ".join(text.split())


def _c_item(code: str, head: str) -> str:
    """The text of the C item that starts with `head` (a one-line #define / static const, or a function through its closing brace at column 0), white space collapsed."""
    start = code.index(head)
    if head.endswith("{"):
        end = code.find("\n}\n", start)
        end = len(code) if end < 0 else end + 2
    else:
        end = code.index("\n", start)
    return _norm(code[start:end])


_DFU_ITEMS = (  # (head, sha256 of its comment-free, white-space-collapsed text), as they were before the fan: USB `DFU!` is the way back after a flash, so none may drift
    ("#define DFU_MAGIC", "7401557aebfb5c27ad27d0da226293ab54a93d471af3dee7baea111fc087fa8b"),
    ("static const char DFU_WORD[]", "73215f7dbc1cdf7b002b8d02d52f1538825a0b72d4808c346b0b7ef6d85f6beb"),
    (
        "void dfu_if_asked(fw_reset cause) {",
        "bddbf66334326e7dd6d5e22651d88dd9153887efb8a7a8ac8672e5d3e1cfe16d",
    ),  # 12-13: also counts watchdog resets (5ec69bf3c, boot-loop breaker); the DFU_MAGIC branch is the old path
    # the magic and the reset: DFU! and the two-axis machine's no-USB fallback
    ("void dfu_enter(void) {", "25170943ed2d28496a1632e3e55bd67d313990f498b7788a6830ff11e57f064d"),
    ("static void watch_dfu(uint8_t c) {", "80f81a25b540669eccacf6a0c64eaad040662b3038a467683625d5fd6828c44b"),
    (
        "static void dfu_watch(const uint8_t *p, size_t n) {",
        "a4d2664c982cc55e48e76e997dd735f55b84e026738fba9310162e800427d571",
    ),
)


def test_the_usb_dfu_path_is_exactly_as_it_was_and_the_fan_comes_after_it():
    """`DFU!\\n` on the link (while off, faulted or booting) -> a magic in TAMP BKP0R -> a system reset -> main() jumps into the ROM before anything else runs (the watchdog and the fan's
    timer included: a reset has cleared TIM8, so PC7 floats there as it did before the fan moved here). It is how an image is flashed remotely and how a bad one is replaced, so its
    words, magic, state gate, jump and place in main() are pinned by hash; changing one is a decision to make on purpose (then update the hash here)."""
    import hashlib

    link = strip_c((SRC / "usb_link.c").read_text())
    for head, want in _DFU_ITEMS:
        assert hashlib.sha256(_c_item(link, head).encode()).hexdigest() == want, (
            f"usb_link.c: {head} changed: the DFU! path is pinned"
        )
    main = strip_c((SRC / "main.c").read_text())
    body = _c_item(main, "int main(void) {")
    # main() opens with the motor supply's gate (PE4 OFF, before anything else, its init re-pinned 2026-12-11), then the reset cause (a pure read of RCC->CSR, no clock
    # needed; 12-13 boot-loop breaker, firmware/g474/core/fw_bootloop.c) and the DFU check: the ROM jump is the same code and comes before the clocks, the fan after them. A DFU jump is always after NVIC_SystemReset (usb_link.c watch_dfu), so PE4 is in the reset state
    # when it runs, and the board's pull-down holds the gate low then (docs/hardware/controller-g474.md, the motor supply).
    assert body.startswith(
        "int main(void) { #ifdef BOARD_HAS_SUPPLY_GATE hal_mpwr_init(); #endif SCB->VTOR = FLASH_BASE; fw_reset reset = hal_reset_cause(); dfu_if_asked(reset); __HAL_DBGMCU_FREEZE_IWDG(); hal_dog_boot(); HAL_Init();"
    )  # (the inits' dog, #834: after the ROM jump, which cannot run under one)
    assert body.count("hal_reset_cause()") == 1  # one read: it clears the reset flags
    assert (
        body.index("hal_mpwr_init();")
        < body.index("dfu_if_asked(reset);")
        < body.index("hal_clock_init();")
        < body.index("hal_fan_init();")
    )
    flash = _norm((paths.FW_G474 / "flash.sh").read_text())
    assert (
        "printf 'DFU!\\n' > \"$port\"" in flash and "0483:df11" in flash and "-a 0 -s 0x08000000:leave" in flash
    )  # the host's side: the word, and the ROM's DFU id
    for name in ("hal_pwm.c", "fw_fan.c"):  # the PWM outputs' files have no part in the reset or the jump
        code = strip_c(((SRC if name.startswith("hal") else CORE) / name).read_text())
        assert not re.search(r"BKP0R|TAMP|DFU|NVIC_SystemReset|SYSCFG|0x1FFF0000", code), f"{name} touches the DFU path"


# ---- the motor supply's gate on PE4 (firmware/g474/core/fw_mpwr.c, firmware/g474/src/hal_mpwr.c): one driver names the pin; the levels and the dwell are the wire's ----
def test_the_motor_supply_gate_is_pe4_and_only_its_driver_names_it():
    """The gate is PE4 (board.h BOARD_MPWR_*); the polarity is one constant (ON level 1: N-channel, gate high = on)."""
    board = strip_c(BOARD.read_text())
    defs = dict(re.findall(r"#define (BOARD_MPWR_\w+)\s+(.+)", board))
    assert (defs["BOARD_MPWR_PORT"], defs["BOARD_MPWR_PIN"], defs["BOARD_MPWR_ON_LEVEL"].strip()) == (
        "GPIOE",
        "GPIO_PIN_4",
        "1U",
    )
    for f in sorted(SRC.glob("*.[ch]")):
        if f.name != "hal_mpwr.c":
            assert not re.search(r"\bGPIOE\b|BOARD_MPWR|GPIO_PIN_4\b", strip_c(f.read_text())), (
                f"{f.name} drives PE4 or names the motor supply's pin"
            )


def test_the_motor_supply_levels_are_the_wires_and_the_dwell_is_the_firmwares():
    """An MPWR's level (fw_mpwr.h FW_MPWR_*) is the host's wiremsg.MPWR_*; the off-dwell (machine.h FW_MPWR_DWELL_S) is read by the host's verb (host/machine/motorsupply.py)."""
    text = strip_c((CORE / "fw_mpwr.h").read_text())
    got = {
        k: int(v.rstrip("U"), 0)
        for k, v in re.findall(r"#define FW_MPWR_(OFF|ON|QUERY)\s+(0x[0-9A-Fa-f]+U?|\d+U?)\b", text)
    }
    assert got == {"OFF": wiremsg.MPWR_OFF, "ON": wiremsg.MPWR_ON, "QUERY": wiremsg.MPWR_QUERY}
    assert const("MPWR_DWELL_S") == 3.0


def test_the_esp_links_baud_is_the_g474s_aux_baud():
    """The ESP32-C3 link's Serial1 baud (firmware/esp32c3-link/src/main.cpp's default `baud`, the value `Serial1.begin(baud, ...)`
    opens with) must equal the G474's BOARD_AUX_BAUD (firmware/g474/machines/stewart/board.h): either side rebuilt at another rate silently
    loses the link, and only the HEALTH aux counters show it. The ESP's rate is changeable at run time over USB; its default is the pin."""
    (g474,) = re.findall(r"#define BOARD_AUX_BAUD\s+(\d+)[uUlL]*\b", strip_c(BOARD.read_text()))
    esp = BOARD.parents[3] / "esp32c3-link" / "src" / "main.cpp"
    (link,) = re.findall(r"\bbaud\s*=\s*(\d+)[uUlL]*\s*[,;]", strip_c(esp.read_text()))
    assert int(link) == int(g474) > 0


def test_the_esp_refusal_the_host_reads_is_the_g474s_own_words():
    """The host tells a full transmit buffer (espaux.Full) from the G474's REPLY text alone, so it must stay the firmware's words
    (firmware/g474/core/fw_app.c aux_send)."""
    from host.machine import espaux

    src = (CORE / "fw_app.c").read_text()
    assert espaux.FULL in src
