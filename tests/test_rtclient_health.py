"""host/rtclient/machine.py: the G474 HEALTH counters that sp2-daemon decodes arrive as `health` events and are logged as the Python link logs
them (host/link/linkwatch.py: a line on change at most once a second, a baseline each minute, a boot report after each connection). #1272."""

from collections.abc import Callable
from pathlib import Path

import pytest

from host.base import stallctx
from host.link.calmodel import IDENTITY
from host.base.clock import Clock
from host.link.linklog import EventLog
from host.rtclient.machine import RtMachine


class Clk(Clock):
    """A link clock the test sets."""

    def __init__(self):
        super().__init__()
        self.t = 0.0

    def now(self) -> float:
        return self.t


def _frame(seq: int, **kw) -> dict:
    """A `health` event as sp2-daemon sends it: the HealthMsg fields the log keeps, lists as JSON arrays (asks climb with seq, up_ms too)."""
    frame = {
        "event": "health",
        "seq": seq,
        "f5_deferred": 0,
        "f5_clipped": 0,
        "stray": 0,
        "bad_crc": 0,
        "tx_refused": 0,
        "tec": [0, 0],
        "rec": [0, 0],
        "asks": [seq] * 6,
        "misses": [0] * 6,
        "skips": [0] * 6,
        "slips": [0] * 6,
        "giveups": [0] * 6,
        "reset": 3,
        "up_ms": seq * 100,
        "down": [0, 0, 0, 0],
        "quiet": [0, 0, 0],
        "tgt": [0, 0, 0],
    }
    return frame | kw


def _machine():
    clk = Clk()
    log = EventLog(clock=clk)
    return clk, log, RtMachine("/dev/null", IDENTITY, Path("sp2-daemon"), clock=clk, log=log)


def test_the_first_health_of_a_connection_is_a_boot_report_and_its_counters_are_logged():
    clk, log, m = _machine()
    clk.t = 1.0
    m.handle_event(_frame(1, reset=3, up_ms=500))
    assert [e["kind"] for e in log.events()] == ["g474_boot", "health"]
    boot, health = log.events("g474_boot")[0], log.events("health")[0]
    assert boot["reset"] == "watchdog" and boot["first"] is True and boot["up_ms"] == 500
    assert health["seq"] == 1 and health["tgt"] == [0, 0, 0] and health["quiet"] == [0, 0, 0]


def test_counters_are_logged_on_change_at_most_once_a_second_and_on_the_baseline():
    clk, log, m = _machine()
    clk.t = 1.0
    m.handle_event(_frame(1))  # boot report + first line
    clk.t = 1.5
    m.handle_event(_frame(2))  # same counters: nothing within the baseline
    clk.t = 2.5
    m.handle_event(_frame(3, tgt=[1, 0, 0]))  # a TARGET drop: a line (1 s after the last)
    clk.t = 62.5
    m.handle_event(_frame(4, tgt=[1, 0, 0]))  # unchanged for a minute: the baseline line
    assert [e["tgt"] for e in log.events("health")] == [[0, 0, 0], [1, 0, 0], [1, 0, 0]]


def test_a_new_connection_starts_with_a_boot_report_again():
    clk, log, m = _machine()
    clk.t = 1.0
    m.handle_event(_frame(1, up_ms=900))
    clk.t = 2.0
    m.handle_event({"event": "link_state", "up": True, "reason": "connected"})
    clk.t = 3.0
    m.handle_event(_frame(2, up_ms=50))  # the board came up again: its uptime fell
    boots = log.events("g474_boot")
    assert [b["first"] for b in boots] == [True, True] and boots[1]["up_ms"] == 50


def test_a_frame_the_host_cannot_read_is_logged_not_dropped():
    clk, log, m = _machine()
    clk.t = 1.0
    m.handle_event(_frame(1, surprise=5))
    assert [e["kind"] for e in log.events("linkwatch_error")] == ["linkwatch_error"]
    assert log.events("health") == []


def test_a_daemon_thread_stall_is_logged_as_the_link_reader_silence_linkstall_counts():
    """sp2-daemon's `thread_stall` (a silence of the link reader, link_watch.rs) is the `thread_stall` line the host's link silences are
    counted from (host/analysis/linkstall.py: ≥250 ms, closed). A field the daemon did not send is None, never 0. #1272."""
    clk, log, m = _machine()
    clk.t = 2.0
    m.handle_event({"event": "thread_stall", "thread": "real-link", "ms": 301.5})
    (stall,) = log.events("thread_stall")
    assert stall["thread"] == "real-link"
    assert stall["ms"] == 301.5
    assert stall["open"] is None and stall["blind_ms"] is None
    assert stall["majflt"] is None and stall["csw"] is None and stall["core_wait_ms"] is None
    assert stall["stacks"] == {"real-link": []}
    assert "thermal" in stall  # None off macOS; the level as it arrived otherwise


def test_a_daemon_silence_is_logged_with_its_counters_the_phase_it_was_held_in_and_no_core_wait_it_did_not_measure():
    """The silence carries what the picture and linkstall read: `ms` exact, the blind time of the report, the counters over it, and the
    phase the watch held it in (`stacks`). `core_wait_ms` is None where the kernel does not give it: a number the host cannot measure is
    not written as 0. #1272."""
    clk, log, m = _machine()
    clk.t = 2.0
    m.handle_event(
        {
            "event": "thread_stall",
            "thread": "real-link",
            "ms": 300.0,
            "open": False,
            "blind_ms": 5.0,
            "majflt": 1,
            "csw": 15,
            "core_wait_ms": None,
            "phase": "poll",
        }
    )
    (stall,) = log.events("thread_stall")
    assert stall["open"] is False and stall["blind_ms"] == 5.0
    assert (stall["majflt"], stall["csw"]) == (1, 15)
    assert stall["core_wait_ms"] is None
    assert stall["stacks"] == {"real-link": ["poll"]}


def test_an_open_silence_is_logged_open_and_a_measured_core_wait_passes_through():
    """A silence still going at 1 s is logged `open`; its closing report follows at its end. A measured core wait is logged as given. #1272."""
    clk, log, m = _machine()
    clk.t = 3.0
    m.handle_event(
        {
            "event": "thread_stall",
            "thread": "real-link",
            "ms": 1000.0,
            "open": True,
            "blind_ms": 0.0,
            "majflt": 0,
            "csw": 2,
            "core_wait_ms": 12.5,
            "phase": "flush",
        }
    )
    (stall,) = log.events("thread_stall")
    assert stall["open"] is True and stall["ms"] == 1000.0
    assert stall["core_wait_ms"] == 12.5
    assert stall["stacks"] == {"real-link": ["flush"]}


def test_a_daemon_hold_asks_for_the_machines_picture_and_the_picture_is_logged_as_stall_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`thread_hold` (a silence of the link reader reached the hold cut) asks the machine's snapshot once, and is logged with the phase the
    reader was in; the picture comes back through the snapshot's report as a `stall_context` line, as realrun logs its own. A
    `thread_stall` asks for no picture. #1272."""
    asked: list[str] = []

    class Picture:
        """A snapshot that takes no picture of its own: it reports fixed fields, as the real one does from a thread of its own."""

        def __init__(self, report: Callable[..., object]) -> None:
            self.report = report

        def take(self, why: str) -> bool:
            asked.append(why)
            if len(asked) > 1:  # the real snapshot's rate limit: no picture within EVERY_S of the last one
                return False
            self.report(context=why, threads=["t"], processes=["p"], vm=["v"])
            return True

    monkeypatch.setattr(stallctx, "Snapshot", Picture)
    clk, log, m = _machine()
    m.handle_event({"event": "thread_hold", "thread": "real-link", "phase": "poll"})
    assert asked == ["real-link"]
    assert log.events("thread_hold")[0]["phase"] == "poll"
    assert log.events("thread_hold")[0]["picture"] is True
    (ctx,) = log.events("stall_context")
    assert ctx["context"] == "real-link" and ctx["vm"] == ["v"]
    m.handle_event({"event": "thread_hold", "thread": "real-link", "phase": "read"})
    assert asked == ["real-link", "real-link"]
    assert log.events("thread_hold")[1]["picture"] is False, "a skipped picture is logged, not silent (rule 13)"
    assert len(log.events("stall_context")) == 1
    m.handle_event({"event": "thread_stall", "thread": "real-link", "ms": 300.0, "phase": "poll"})
    assert asked == ["real-link", "real-link"]
