"""The order of the host's and the G474's timeouts (#1123, #1110 SC3): the host must give up, report or retry before the board holds.

The real link is the daemon's (rtcore sp2-daemon, #1303: the Python link is retired), so the host's numbers are the daemon's constants, read from
its source as written; the board's is firmware/g474/core/fw_cfg.h, read through host/base/fwcfg.py. Changing one side alone fails here.
The emulator's link timeout is longer than FW_USB_QUIET on purpose (host/session/machsel.py), so only the real link is judged."""

from __future__ import annotations

import re
from pathlib import Path

from host.base.fwcfg import const
from host.base.linkvocab import REPLY_TIMEOUT
from host.base.rate import FIRMWARE_HZ

RTCORE_SRC = Path(__file__).resolve().parents[1] / "rtcore" / "crates" / "sp2-daemon" / "src"


def _daemon_const(file: str, name: str) -> float:
    """A daemon timeout as the source spells it: `[pub[(crate)]] const NAME: f64 = <number>;`."""
    m = re.search(
        rf"^\s*(?:pub(?:\(crate\))?\s+)?const {name}: f64 = ([0-9.]+);", (RTCORE_SRC / file).read_text(), re.M
    )
    assert m is not None, f"{name} is not a plain f64 const in {file}"
    return float(m.group(1))


LINK_TIMEOUT = _daemon_const(
    "serial_io.rs", "LINK_TIMEOUT_S"
)  # s: the daemon's silence bound on the board's link (serial_io.rs)
LINK_STALL = _daemon_const(
    "serial_io/status_clock.rs", "LINK_STALL_S"
)  # s: the daemon's stall cut, one source for both cuts (serial_io/status_clock.rs)
USB_QUIET = const("USB_QUIET")  # s: the G474 holds (host_quiet) after this much host silence (fw_cfg.h FW_USB_QUIET)


def test_a_status_period_is_no_lost_link_and_a_lost_link_comes_before_the_boards_hold():
    assert 1 / FIRMWARE_HZ < LINK_TIMEOUT < USB_QUIET


def test_a_stall_is_reported_before_it_costs_the_link():
    """The daemon's stall cut (serial_io/status_clock.rs LINK_STALL_S, 40 ms) is under its link bound (LINK_TIMEOUT_S, 50 ms): a stall is reported
    before it costs the link."""
    assert LINK_STALL < LINK_TIMEOUT


def test_the_host_and_the_daemon_wait_the_same_time_for_a_reply():
    """The daemon gives a command up after REPLY_TIMEOUT_S, and host/shadow/engine.py calls the same command unanswered after REPLY_TIMEOUT
    (#1727): two waits apart would replay a command the daemon had already given up."""
    assert _daemon_const("serial_handshake.rs", "REPLY_TIMEOUT_S") == REPLY_TIMEOUT
