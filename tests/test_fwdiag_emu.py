"""LOG! on the emulated G474 (the C core and its sim_app.c, the same text fw_diag.c writes on the board): what `fw log` hands on. The fields the
emulator does not model read 0 or empty; the history is the core's own console lines, byte for byte (the last 1536 bytes of them, as the
board's ring keeps them)."""

import re

from host.emu.corebuild import BUILD
from hwc.motor.emu.app import AppC


def log_of(app: AppC, now: float) -> str:
    app.up_bytes()  # (drained: the frames written before the word are not the answer)
    app.rx(now, b"LOG!\n")
    return app.up_bytes().decode("ascii")


def test_log_parses_and_says_what_the_emulator_models():
    text = log_of(AppC(BUILD, 0.0, reset=0), 0.0)
    assert text.startswith("N |reset=0\nM \nP tick n=0 avg=0 max=0 ")
    assert re.findall(r"^L (\d+) ", text, re.M) == ["0", "1", "2", "3", "4", "5"]
    assert "starved 30 ms or more: 0 times, longest 0 ms, iwdg pr=0 rlr=0\n" in text  # not modelled: 0


def test_the_reset_cause_is_the_boots():
    app = AppC(BUILD, 0.0, reset=3)  # FW_RESET_WATCHDOG
    assert log_of(app, 0.0).startswith("N |reset=3\n")


def test_usb_counts_the_packets_before_the_word_as_the_board_does():
    app = AppC(BUILD, 0.0, reset=0)
    app.rx(0.0, b"\x00")
    app.rx(0.0, b"\x00")
    assert " usb n=2 max=" in log_of(app, 0.0)


def test_the_history_is_the_cores_console_lines_as_the_ring_keeps_them():
    app = AppC(
        BUILD, 0.0, reset=3
    )  # a watchdog reset: the core says why on its console at boot (fw_app.c: "E watchdog reset")
    console = app.console()
    assert console == "E watchdog reset\n"
    last_leg, _, rest = log_of(app, 0.0).rpartition("\nL 5 ")
    assert (
        last_leg and rest.partition("\n")[2] == console + "LOG end\n"
    )  # the ring holds the core's own line, nothing added
