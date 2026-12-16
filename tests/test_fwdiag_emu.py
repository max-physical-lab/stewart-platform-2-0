"""LOG! on the emulated G474 (the C core and its sim_app.c, the same text fw_diag.c writes on the board) parses with host/link/fwdiag.py, the
parser the real machine's answer uses too. The emulator's fields it does not model read 0 or empty; the history is the core's own console
lines, byte for byte (the last 1536 bytes of them, as the board's ring keeps them)."""

from host.emu.applib import AppC
from host.link.fwdiag import parse_log


def log_of(app: AppC, now: float) -> str:
    app.up_bytes()  # (drained: the frames written before the word are not the answer)
    app.rx(now, b"LOG!\n")
    return app.up_bytes().decode("ascii")


def test_log_parses_and_says_what_the_emulator_models():
    app = AppC(0.0, reset=0)
    text = log_of(app, 0.0)
    got = parse_log(text)
    assert got["reset"] == 0 and got["boot"] == "" and got["boot2"] == ""
    assert [leg["leg"] for leg in got["legs"]] == [0, 1, 2, 3, 4, 5]
    assert got["tick"] == {"n": 0, "avg": 0, "max": 0} and got["starve"] == {"n": 0, "longest_ms": 0}  # not modelled: 0
    assert got["iwdg"] == {"pr": 0, "rlr": 0}


def test_the_reset_cause_is_the_boots():
    app = AppC(0.0, reset=3)  # FW_RESET_WATCHDOG
    assert parse_log(log_of(app, 0.0))["reset"] == 3


def test_usb_counts_the_packets_before_the_word_as_the_board_does():
    app = AppC(0.0, reset=0)
    app.rx(0.0, b"\x00")
    app.rx(0.0, b"\x00")
    assert parse_log(log_of(app, 0.0))["usb"]["n"] == 2


def test_the_history_is_the_cores_console_lines_as_the_ring_keeps_them():
    app = AppC(
        0.0, reset=3
    )  # a watchdog reset: the core says why on its console at boot (fw_app.c: "E watchdog reset")
    console = app.console()
    assert console == "E watchdog reset\n"
    got = parse_log(log_of(app, 0.0))
    assert got["history"] == console  # the ring holds the core's own line, nothing added
    assert got["reset"] == 3
