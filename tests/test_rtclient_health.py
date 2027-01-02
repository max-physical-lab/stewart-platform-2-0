"""host/rtclient/machine.py: the G474 HEALTH counters that sp2-daemon decodes arrive as `health` events and are logged as the Python link logs
them (hwc/motor/linkwatch.py: a line on change at most once a second, a baseline each minute, a boot report after each connection). #1272.
The frames are kept for health() and host_silence(), which say "not measured" until one has come (#1346)."""

import dataclasses
import inspect
import json
import math
import socket
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import hwc.motor.health as health_mod
import hwc.motor.daemonmachine as daemon_mod
from host.base import stallctx
from hwc.motor.clock import Clock
from hwc.motor.eventlog import EventLog
from hwc.motor.linkvocab import FanState, LinkError, MpwrState
from hwc.motor import wire
from host.link.calmodel import IDENTITY
from hwc.motor import silence
from hwc.motor.silence import HostSilence
from host.rtclient.machine import RtMachine
from hwc.motor.protocol import (
    KIND_BIN_TAPE,
    KIND_BIN_TELEMETRY,
    KIND_JSON_EVENT,
    PROTOCOL,
    tape_sample_bytes,
    telemetry_bytes,
    Telemetry,
    pack_frame,
    read_frame,
)
from host.served import realturn
from host.session import hostframe
from tests.rtstub import rt_machine
from host.base.machines import STEWART
from hwc.motor.wirehealth import HEALTH_PERIOD_S, HEALTH_STALE_FRAMES

# the health event sp2-daemon sends with every tail set: the same file its Rust test reads (rtcore/crates/sp2-daemon/src/protocol.rs)
GOLDEN = Path(__file__).parent / "fixtures" / "ipc_health_event.json"
# the host clock reads this much more than the daemon's link time (the daemon's origin is its own): the telemetry offset maps it back (#1420)
DAEMON_OFFSET = 1000.0


class Clk(Clock):
    """A link clock the test sets."""

    def __init__(self):
        super().__init__()
        self.t = 0.0

    def now(self) -> float:
        return self.t


def health_frame(seq: int, **kw: Any) -> dict[str, Any]:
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
    m = rt_machine(IDENTITY, clock=clk, log=log)
    _telemetry(m, clk)  # a connection's HEALTH is mapped through the telemetry offset, which its first telemetry sets
    return clk, log, m


def _telemetry(m: RtMachine, clk: Clk) -> None:
    """A telemetry frame the daemon sent now: handle_telemetry sets the offset from it."""
    m.handle_telemetry(
        Telemetry(
            t_s=clk.t - DAEMON_OFFSET,
            state="off",
            board_state=None,
            mode_kind="",
            qok=0,
            flags=0,
            drives=(),
            pose=(),
            q_cmd=(),
            q_read=(),
            theta_s=0.0,
            jitter_p50_ms=0.0,
            jitter_p99_ms=0.0,
            jitter_max_ms=0.0,
            ticks=0,
            overruns=0,
            trips=0,
            cfg=0,
            t_read=(),
            board_now_s=float("nan"),
            board_off_s=float("nan"),
            link_s=clk.t
            - DAEMON_OFFSET,  # (the daemon's link time, its wall clock on REAL: a known one, so no link-time gap is logged)
            relabels=(0,) * 6,
            fw=1,
        )
    )


def _arrive(m: RtMachine, clk: Clk, seq: int, **kw) -> None:
    """A HEALTH frame the daemon received now: its receipts are the daemon's wall and link time at the host clock's now."""
    m.handle_event(health_frame(seq, rx_s=clk.t - DAEMON_OFFSET, rx_link_s=clk.t - DAEMON_OFFSET, **kw))


def test_the_first_health_of_a_connection_is_a_boot_report_and_its_counters_are_logged():
    clk, log, m = _machine()
    assert isinstance(m, RtMachine)  # (the rtcore daemon's machine: the row is the Rust link's)
    clk.t = 1.0
    _arrive(m, clk, 1, reset=3, up_ms=500)
    assert [e["kind"] for e in log.events()] == ["firmware", "g474_boot", "health"]  # (the image, #1893, then its boot)
    boot, health = log.events("g474_boot")[0], log.events("health")[0]
    assert boot["reset"] == "watchdog" and boot["first"] is True and boot["up_ms"] == 500
    assert health["seq"] == 1 and health["tgt"] == [0, 0, 0] and health["quiet"] == [0, 0, 0]


def test_counters_are_logged_on_change_at_most_once_a_second_and_on_the_baseline():
    clk, log, m = _machine()
    assert isinstance(m, RtMachine)  # (the rtcore daemon's machine: the row is the Rust link's)
    clk.t = 1.0
    _arrive(m, clk, 1)  # boot report + first line
    clk.t = 1.5
    _arrive(m, clk, 2)  # same counters: nothing within the baseline
    clk.t = 2.5
    _arrive(m, clk, 3, tgt=[1, 0, 0])  # a TARGET drop: a line (1 s after the last)
    clk.t = 62.5
    _arrive(m, clk, 4, tgt=[1, 0, 0])  # unchanged for a minute: the baseline line
    assert [e["tgt"] for e in log.events("health")] == [[0, 0, 0], [1, 0, 0], [1, 0, 0]]


def test_a_new_connection_starts_with_a_boot_report_again():
    clk, log, m = _machine()
    clk.t = 1.0
    _arrive(m, clk, 1, up_ms=900)
    clk.t = 2.0
    m.handle_event({"event": "link_state", "up": True, "reason": "connected"})
    clk.t = 3.0
    _arrive(m, clk, 2, up_ms=50)  # the board came up again: its uptime fell
    boots = log.events("g474_boot")
    assert [b["first"] for b in boots] == [True, True] and boots[1]["up_ms"] == 50


def test_a_frame_the_host_cannot_read_is_logged_not_dropped():
    clk, log, m = _machine()
    assert isinstance(m, RtMachine)  # (the rtcore daemon's machine: the row is the Rust link's)
    clk.t = 1.0
    _arrive(m, clk, 1, surprise=5)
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


@pytest.mark.parametrize("thread_name", ["real-link", "target"])
def test_a_daemon_silence_is_logged_with_its_counters_the_phase_it_was_held_in_and_no_core_wait_it_did_not_measure(
    thread_name: str,
):
    """The silence carries what the picture and linkstall read: `ms` exact, the blind time of the report, the counters over it, and the
    phase the watch held it in (`stacks`). `core_wait_ms` is None where the kernel does not give it: a number the host cannot measure is
    not written as 0. #1272."""
    clk, log, m = _machine()
    clk.t = 2.0
    m.handle_event(
        {
            "event": "thread_stall",
            "thread": thread_name,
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
    assert stall["stacks"] == {thread_name: ["poll"]}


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


@pytest.mark.parametrize("thread_name", ["real-link", "target"])
def test_a_daemon_hold_asks_for_the_machines_picture_and_the_picture_is_logged_as_stall_context(
    monkeypatch: pytest.MonkeyPatch,
    thread_name: str,
) -> None:
    """`thread_hold` (a silence reached the watch's hold cut) asks the machine's snapshot once, and is logged with the phase the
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
    m.handle_event({"event": "thread_hold", "thread": thread_name, "phase": "poll"})
    assert asked == [thread_name]
    assert log.events("thread_hold")[0]["phase"] == "poll"
    assert log.events("thread_hold")[0]["picture"] is True
    (ctx,) = log.events("stall_context")
    assert ctx["context"] == thread_name and ctx["vm"] == ["v"]
    m.handle_event({"event": "thread_hold", "thread": thread_name, "phase": "read"})
    assert asked == [thread_name, thread_name]
    assert log.events("thread_hold")[1]["picture"] is False, "a skipped picture is logged, not silent (rule 13)"
    assert len(log.events("stall_context")) == 1
    m.handle_event({"event": "thread_stall", "thread": thread_name, "ms": 300.0, "phase": "poll"})
    assert asked == [thread_name, thread_name]


def _golden() -> dict:
    return json.loads(GOLDEN.read_text())


class _NoDaemon:
    """A daemon process that runs and sends nothing (the test starts no daemon)."""

    sock_path = "/nonexistent/sp2-daemon.sock"

    def __init__(self, *args, **kwargs):
        pass

    def poll(self):
        return None

    def close(self):
        pass


class _SilentClient:
    """An IPC client that answers the ping and sends no telemetry."""

    rx_error = None
    connected = True

    def __init__(self, *args, **kwargs):
        pass

    pong = f"pong {PROTOCOL}"

    def rpc(self, *args, **kwargs):
        return self.pong

    def latest_telemetry(self):
        return None

    def close(self, *args, **kwargs):
        pass


def test_the_daemon_health_event_has_exactly_the_healthmsg_fields():
    """The contract between sp2-daemon and the host: the event's keys are the HealthMsg fields, the tag, the receipts the daemon read the
    frame at (`rx_s` on the wall clock, `rx_link_s` on link time), and the daemon's two drop counts (#1675), no more and no fewer."""
    assert set(_golden()) - {"event", "rx_s", "rx_link_s", "telem_dropped", "tube_overflow"} == {
        f.name for f in dataclasses.fields(wire.HealthMsg)
    }
    assert _golden()["rx_s"] >= 0 and _golden()["rx_link_s"] >= 0


def test_a_health_event_with_every_tail_reads_as_the_host_fields():
    clk, _, m = _machine()
    clk.t = 1.0
    m.handle_event(_golden() | {"rx_s": clk.t - DAEMON_OFFSET, "rx_link_s": clk.t - DAEMON_OFFSET})
    ((t, msg),) = m.health()
    assert t == 1.0 and msg.seq == 7 and msg.reset == 3 and msg.up_ms == 500
    assert msg.fan == FanState(level=500, pm=480, duty=470, kick=False)
    assert msg.mpwr == MpwrState(on=True, ms=1200, dwell_ms=0)
    assert msg.ambiguous[0] is None and msg.ambiguous[1] == pytest.approx(math.radians(1.5)), (
        "radians, as the daemon sent them"
    )
    assert msg.quiet == (3, 1, 250) and msg.down == (0, 1, 0, 2) and msg.tgt == (4, 0, 1)
    assert msg.turns == (1, -2, 3, 0, 0, 0) and msg.aux == (1, 2, 3, 4, 5, 6, 7)
    assert m.stats["telem_dropped"] == 3 and m.stats["tube_overflow"] == 5  # the daemon's counts, kept out of HealthMsg


def test_the_daemon_drop_counts_are_in_the_stats_and_logged_once_per_rise():
    clk, log, m = _machine()
    clk.t = 1.0
    _arrive(m, clk, 1, telem_dropped=3, tube_overflow=5)
    assert (
        m.stats["telem_dropped"] == 3 and m.stats["tube_overflow"] == 5
    )  # the frame's host.link, beside the other daemon counts
    assert [(e["total"], e["new"]) for e in log.events("rt_telem_dropped")] == [(3, 3)]
    assert [(e["total"], e["new"]) for e in log.events("rt_tube_overflow")] == [(5, 5)]
    assert log.events("rt_telem_dropped")[0]["cause"] and log.events("rt_tube_overflow")[0]["cause"]
    clk.t = 2.0
    _arrive(m, clk, 2, telem_dropped=3, tube_overflow=7)  # only the tube count rose
    assert [(e["total"], e["new"]) for e in log.events("rt_telem_dropped")] == [(3, 3)]
    assert [(e["total"], e["new"]) for e in log.events("rt_tube_overflow")] == [(5, 5), (7, 2)]
    assert m.stats["telem_dropped"] == 3 and m.stats["tube_overflow"] == 7
    # a frame with no usable rx_s is refused, but its drop counts are still taken (#1675)
    m.handle_event(health_frame(3, rx_s=None, telem_dropped=4, tube_overflow=7))
    assert m.stats["telem_dropped"] == 4
    assert [(e["total"], e["new"]) for e in log.events("rt_telem_dropped")] == [(3, 3), (4, 1)]
    assert [msg.seq for _, msg in m.health()] == [1, 2]


def test_the_host_silence_is_the_last_health_quiet_tail_and_not_measured_before_one():
    clk, _, m = _machine()
    assert m.host_silence() is None  # not measured: no HEALTH has come
    clk.t = 1.0
    _arrive(m, clk, 1, quiet=[3, 1, 250])
    live = m.host_silence()
    assert live is not None and live.quiet and live.episodes == 3 and live.longest_s == pytest.approx(0.25)
    assert live.why is not None
    clk.t = 2.0
    _arrive(m, clk, 2, quiet=[3, 0, 250])  # the host came back
    assert m.host_silence() == HostSilence(False, 3, 0.25, None)
    clk.t = 3.0
    _arrive(m, clk, 3, quiet=None)  # a firmware without the tail: nothing is measured
    assert m.host_silence() is None


def test_health_keeps_the_last_frames_oldest_first(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(health_mod, "HEALTH_KEEP", 3)
    clk, _, m = _machine()
    for seq in range(1, 6):
        clk.t = float(seq)
        _arrive(m, clk, seq)
    assert [(t, msg.seq) for t, msg in m.health()] == [(3.0, 3), (4.0, 4), (5.0, 5)]


def test_a_new_open_forgets_the_health_of_the_connection_before(monkeypatch: pytest.MonkeyPatch):
    """The last connection's HEALTH is not this machine's state: a reopen starts with none, so the silence reads not measured until the new daemon's.
    Its telemetry offset goes too: a new daemon has its own link origin (#1420)."""
    monkeypatch.setattr(daemon_mod, "RtDaemonProcess", _NoDaemon)
    monkeypatch.setattr(daemon_mod, "RtClient", _SilentClient)
    monkeypatch.setattr(daemon_mod, "open_telemetry_s", lambda *_: 0.0)  # no telemetry: the open refuses at once
    clk, _, m = _machine()
    clk.t = 1.0
    _arrive(m, clk, 1, quiet=[3, 1, 250])
    assert m.host_silence() is not None
    with pytest.raises(LinkError, match="no telemetry"):
        m.open()
    assert m.health() == [] and m.host_silence() is None
    # no telemetry since the reopen: no offset maps this receipt, so its time is unknown: kept untimed (its named legs hold at any age, no delta,
    # no silence; #1346 Boss ruling), not dropped
    _arrive(m, clk, 2, quiet=[3, 1, 250])
    assert [t for t, _ in m.health()] == [None] and m.host_silence() is None


def test_the_frame_says_not_measured_until_a_health_frame_has_come_and_the_simulation_has_no_silence():
    assert hostframe.silence_fields(None) == {"quiet": None, "why": hostframe.NOT_MEASURED}
    assert hostframe.silence_fields(HostSilence(True, 3, 0.25, "held")) == {"quiet": True, "why": "held"}
    assert hostframe.silence_fields(hostframe.NO_SILENCE) == {"quiet": False, "why": None}


def test_a_health_is_current_within_the_bound_and_stale_after_it_while_the_history_keeps_it():
    """The G474 has stopped reporting when no HEALTH has come within HEALTH_STALE_S of the host's clock: then its silence is not measured (None)
    and its named legs keep their names with no Δ ({1: None}: the ambiguity persists at any age, #1434), and the frame stays in health() for the
    logs and the calibration that read the history (#1346, reviewer item 1)."""
    d = math.radians(1.5)
    clk, _, m = _machine()
    clk.t = 1.0
    _arrive(m, clk, 1, quiet=[3, 1, 250], ambiguous=[None, d, None, None, None, None])
    clk.t = 1.0 + silence.HEALTH_STALE_S - 0.01
    assert m.current_health() is not None and m.host_silence() is not None
    assert realturn.named_legs(m) == {1: d}
    clk.t = 1.0 + silence.HEALTH_STALE_S + 0.01
    assert m.current_health() is None
    assert m.host_silence() is None
    # the ambiguity persists at any age (the gate); a stale HEALTH gives no Δ (#1346)
    assert realturn.named_legs(m) == {1: None}
    assert [msg.seq for _, msg in m.health()] == [1]


def test_a_health_is_current_only_within_the_bound_and_a_nan_clock_is_stale():
    msg = object()
    assert silence.current([], 1.0) is None
    assert silence.current([(1.0, msg)], 1.0 + silence.HEALTH_STALE_S - 0.01) == (1.0, msg)
    assert silence.current([(1.0, msg)], 1.0 + silence.HEALTH_STALE_S + 0.01) is None
    assert silence.current([(1.0, msg)], math.nan) is None  # no comparison with NaN holds: stale, never fresh


def test_the_health_bound_is_three_g474_periods_read_from_the_firmware():
    """FW_HEALTH_TICKS (80 STATUS ticks, fw_app.h) at FW_TICK (1/800 s, fw_cfg.h) is 10 Hz; the bound is three of its periods, named."""
    assert HEALTH_PERIOD_S == pytest.approx(0.1)
    assert HEALTH_STALE_FRAMES == 3
    assert silence.HEALTH_STALE_S == pytest.approx(0.3)


def test_the_frame_block_takes_its_silence_from_the_caller_with_no_default():
    """A machine's silence is said by its caller (rule 13): a default would read a machine with a link as the simulation's no-silence."""
    param = inspect.signature(hostframe.block).parameters["silence"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is inspect.Parameter.empty


def test_a_health_is_stamped_at_its_receipt_on_the_host_clock_so_a_backlog_reads_stale():
    """#1420: a frame's host time is its receipt (the daemon's link time, read at the serial read) mapped onto the host clock with the link
    offset, not the time the host read it. A frame the ring or the socket held for 0.25 s is current at the read and stale 0.1 s later."""
    clk, _, m = _machine()
    clk.t = 10.0
    late = clk.t - DAEMON_OFFSET - 0.25  # received at host time 9.75, read at 10.0
    m.handle_event(health_frame(1, rx_s=late, rx_link_s=late))
    assert m.health()[-1][0] == pytest.approx(9.75)
    assert m.current_health() is not None  # 0.25 s old: within the 0.3 s bound
    clk.t = 10.1
    assert m.current_health() is None  # 0.35 s old: the backlog reads stale
    assert m.host_silence() is None


def test_a_health_frame_with_no_usable_receipt_or_before_any_telemetry_is_logged_and_not_kept():
    """#1420: a receipt the daemon could not read (JSON null), a non-number or a boolean is refused and logged; so is a frame that comes before any
    telemetry has set the offset that maps the daemon's link time onto the host clock. None of them is kept as current."""
    clk, log, m = _machine()
    clk.t = 1.0
    for rx in (None, "1.0", True):
        m.handle_event(health_frame(1, rx_s=rx, rx_link_s=clk.t - DAEMON_OFFSET))
    assert [e["kind"] for e in log.events("linkwatch_error")] == ["linkwatch_error"] * 3
    assert m.health() == [] and m.current_health() is None
    unmapped = rt_machine(IDENTITY, clock=clk, log=log)
    unmapped.handle_event(health_frame(1, rx_s=clk.t - DAEMON_OFFSET, rx_link_s=clk.t - DAEMON_OFFSET))
    # kept untimed (Boss ruling, #1346)
    assert [t for t, _ in unmapped.health()] == [None] and unmapped.current_health() is None
    assert len(log.events("linkwatch_error")) == 3  # the three unusable receipts only; the untimed frame is no error


def test_a_stamp_after_the_read_is_no_fresh_health_and_the_bound_holds_at_its_edge():
    msg = object()
    assert silence.current([(2.0, msg)], 1.0) is None  # a stamp after the read is no answer
    assert silence.current([(1.0, msg)], 1.0) == (1.0, msg)  # age 0: current


VERSION = int(PROTOCOL.rsplit("/", 1)[1])


@pytest.mark.parametrize("pong", ["pong", "pong sp2.rt/0", *(f"pong sp2.rt/{VERSION + n}" for n in (-1, 1))])
def test_a_daemon_that_speaks_another_protocol_is_refused_at_open_naming_both_versions(
    monkeypatch: pytest.MonkeyPatch, pong: str
):
    """#1327: v2 frames are other sizes, and a tape batch of one can be a whole number of the other's samples (540 B: 5 of v2, 9 of v1): the
    sizes cannot refuse a daemon that speaks another version, its ping reply does (a v1 daemon answers a bare "pong")."""
    monkeypatch.setattr(daemon_mod, "RtDaemonProcess", _NoDaemon)
    monkeypatch.setattr(daemon_mod, "RtClient", type("_OldClient", (_SilentClient,), {"pong": pong}))
    _, _, m = _machine()
    theirs = pong.removeprefix("pong").strip() or "sp2.rt/1"
    with pytest.raises(LinkError, match=f"speaks {theirs}, this host {PROTOCOL}"):
        m.open()


@pytest.mark.parametrize(
    "kind, size",
    [(KIND_BIN_TELEMETRY, telemetry_bytes(STEWART.n) - 16), (KIND_BIN_TAPE, 32 * (tape_sample_bytes(STEWART.n) - 4))],
)
def test_a_frame_of_the_last_versions_size_ahead_of_the_pong_refuses_the_daemon_and_is_never_read(
    monkeypatch: pytest.MonkeyPatch, kind: int, size: int
):
    """The daemon streams from the moment it is connected, so the ping's answer may come second: sp2.rt/15's telemetry was 16 B shorter than /16's, its
    tape sample 4 B (32 samples at most in a batch: rtcore ipc.rs TAPE_BATCH_MAX)."""
    path = Path(tempfile.mkdtemp()) / "rt.sock"  # short: AF_UNIX paths are capped near 104 bytes
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)

    def old_daemon() -> None:
        sock, _ = listener.accept()
        with sock:
            ping = read_frame(sock)
            assert ping is not None
            sock.sendall(pack_frame(kind, bytes(size)))
            reply = {
                "event": "reply",
                "id": json.loads(ping[1])["id"],
                "ok": True,
                "text": f"pong sp2.rt/{VERSION - 1}",
            }
            sock.sendall(pack_frame(KIND_JSON_EVENT, json.dumps(reply).encode()))
            try:
                read_frame(sock)  # until the host closes
            except (EOFError, OSError):
                pass  # (the host closed with this reply unread: its close resets the read, it is not a frame)

    daemon = threading.Thread(target=old_daemon, daemon=True)
    daemon.start()
    monkeypatch.setattr(daemon_mod, "RtDaemonProcess", type("_Old", (_NoDaemon,), {"sock_path": path}))
    _, _, m = _machine()
    read: list = []
    monkeypatch.setattr(m, "handle_telemetry", read.append)
    m.on_tape_cb = read.append
    with pytest.raises(LinkError, match=f"{PROTOCOL}\\): the daemon speaks another protocol version"):
        m.open()
    listener.close()
    daemon.join(10)
    assert not read
