"""host/rtclient/machine.py: the daemon's steady-CONFIG outcomes (`config_reply`) and any event this host does not know are logged,
never dropped (#1278, rule 13)."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.base.clock import Clock
from host.link.calmodel import IDENTITY
from host.base.eventlog import EventLog
from host.rtclient.env import Binary
from host.rtclient.machine import FAULT_TEXT_ROWS, RtMachine
from tests.rtstub import rt_machine
from tests.test_rtclient_health import health_frame


class _Linked(RtMachine):
    """An RtMachine whose daemon client answers telemetry with a frame that says the link is up."""

    def __init__(self, link_s: float = 7.0) -> None:
        clk = _FixedClock(10.0)
        super().__init__(
            "/dev/null", IDENTITY, Binary("env", Path("sp2-daemon"), present=False), clock=clk, log=EventLog(clock=clk)
        )
        frame = _up_frame(link_s=link_s)
        self._client = cast(Any, SimpleNamespace(connected=True, latest_telemetry=lambda: frame))
        self.handle_telemetry(frame)


def _machine():
    clk = Clock(1.0)
    log = EventLog(clock=clk)
    return log, rt_machine(IDENTITY, clock=clk, log=log)


def test_a_telemetry_without_its_link_block_shows_every_link_count_as_none_not_missing():
    from host.rtclient.protocol import LINK_COUNTS

    stats = _Linked().stats
    assert all(k in stats and stats[k] is None for k in (*LINK_COUNTS, "max_gap"))


def test_a_reply_nobody_waits_for_is_logged_not_dropped():
    log, m = _machine()
    m.handle_event({"event": "reply_unmatched", "id": 9, "ok": True, "text": "late"})
    [e] = log.events("rt_reply_unmatched")
    assert (e["id"], e["ok"], e["text"]) == (9, True, "late")


def test_an_aux_line_without_a_seq_is_logged_as_malformed_and_never_fed_to_the_link(monkeypatch: pytest.MonkeyPatch):
    log, m = _machine()
    fed: list[tuple[Any, ...]] = []

    def feed(*a: Any, **_k: Any) -> None:
        fed.append(a)

    monkeypatch.setattr(m.link, "feed", feed)
    m.handle_event({"event": "aux_line", "text": "pong 1"})
    m.handle_event({"event": "aux_line", "seq": "3", "text": "pong 2"})
    assert [e["fields"] for e in log.events("aux_malformed")] == [["event", "text"], ["event", "seq", "text"]]
    assert fed == []


def test_a_follow_diagnosis_reaches_the_link_log():
    log, m = _machine()
    m.handle_event(json.loads((Path(__file__).parent / "fixtures" / "ipc_follow_diag_event.json").read_text()))
    assert [(e["n"], e["leg"]) for e in log.events("follow_diag")] == [(2, 4)] and not log.events("rt_event_unknown")


def test_a_steady_config_outcome_is_logged_with_its_seq_and_text():
    log, m = _machine()
    m.handle_event({"event": "config_reply", "seq": 7, "ok": True, "text": "config ok"})
    m.handle_event({"event": "config_reply", "seq": 8, "ok": False, "text": "reply timeout"})
    rows = log.events("rt_config_reply")
    assert [(e["seq"], e["ok"], e["text"]) for e in rows] == [(7, True, "config ok"), (8, False, "reply timeout")]


def test_an_event_the_host_does_not_know_is_logged_not_dropped():
    log, m = _machine()
    m.handle_event({"event": "from_a_newer_daemon", "x": 1})
    [e] = log.events("rt_event_unknown")
    assert e["event"] == "from_a_newer_daemon"


def test_the_telemetry_a_slow_client_missed_is_logged_with_its_running_total():
    log, m = _machine()
    m.handle_event({"event": "telemetry_dropped", "dropped": 130})
    [e] = log.events("rt_telemetry_dropped")
    assert e["dropped"] == 130
    assert log.events("rt_event_unknown") == []


def test_the_tape_a_stalled_client_missed_is_logged_with_its_running_total():
    log, m = _machine()
    m.handle_event({"event": "tape_dropped", "dropped": 4800})
    [e] = log.events("rt_tape_dropped")
    assert e["dropped"] == 4800
    assert log.events("rt_event_unknown") == []


def test_the_events_the_daemon_could_not_queue_are_logged_with_their_running_total():
    log, m = _machine()
    m.handle_event({"event": "events_dropped", "dropped": 3})
    [e] = log.events("rt_events_dropped")
    assert e["dropped"] == 3
    assert log.events("rt_event_unknown") == []


def test_a_stop_outcome_is_logged_as_stop_stop_refused_or_stop_failed_with_its_cause():
    """#1303: the daemon's `stop_outcome` is one of the three stop rows, by its `ok` and `refused`, with its cause and text."""
    log, m = _machine()
    for cause, ok, refused, text in (
        ("connect", True, False, "the board accepted it"),
        ("operator", False, True, "the board refused it: stop: not while off"),
        ("link_loss", False, False, "not written as the link went down (read: EIO): EIO"),
    ):
        m.handle_event({"event": "stop_outcome", "cause": cause, "ok": ok, "refused": refused, "text": text})
    rows = [(e["kind"], e["cause"], e["why"]) for e in log.events() if e["kind"].startswith("stop")]
    assert rows == [
        ("stop", "connect", "the board accepted it"),
        ("stop_refused", "operator", "the board refused it: stop: not while off"),
        ("stop_failed", "link_loss", "not written as the link went down (read: EIO): EIO"),
    ]
    assert log.events("rt_event_unknown") == []


def test_a_daemon_stop_outcome_records_who_stopped_the_machine_and_says_it_in_the_hub_log(
    caplog: pytest.LogCaptureFixture,
):
    """#1665: a stop sp2-daemon wrote on its own (recovery expired) is the recorded stop (stopnote.daemon_stop, through the machine's
    link.stopped, so frame.board and status name it), and the hub log gets the line the link log alone used to keep."""
    import logging

    from host.link import stopnote

    _log, m = _machine()
    with caplog.at_level(logging.INFO):
        m.handle_event(
            {
                "event": "stop_outcome",
                "cause": "recovery",
                "ok": True,
                "refused": False,
                "text": "the board accepted it",
            }
        )
    last = m.link.stopped
    assert last is not None and last.cause == "recovery" and "the board accepted it" in last.by
    assert any("recovery" in r.getMessage() for r in caplog.records)  # (the hub log's line)
    assert stopnote.written(last, "stop", 999.0) is last  # (a later host-written stop does not replace it)


def test_a_tube_exit_is_logged_with_its_pose_and_distance():
    """#1539: the daemon's pose filter stood outside the error ball of the certified stream targets: one row per excursion, never dropped."""
    log, m = _machine()
    pose = [1.0, 2.0, 3.0, 0.5, -0.5, 0.25]
    m.handle_event({"event": "tube_exit", "pose": pose, "dist_mm": 2.75})
    [e] = log.events("rt_tube_exit")
    assert (e["pose"], e["dist_mm"]) == (pose, 2.75)
    assert log.events("rt_event_unknown") == []


def test_a_gyro_blind_is_logged_with_its_cause_named_and_when_it_began():
    """#1617: the moving-gyro alarm, driven, blind past a gap and its refill: one row with the cause in words (the telemetry's `gyro_state` code)."""
    log, m = _machine()
    m.handle_event({"event": "gyro_blind", "state": 6, "since_link_s": 12.5, "blind_s": 1.0})
    m.handle_event({"event": "gyro_blind", "state": 99, "since_link_s": 20.0, "blind_s": 1.0})
    rows = [(e["cause"], e["since_link_s"], e["blind_s"]) for e in log.events("gyro_blind")]
    assert rows == [
        ("blind: gyro range not confirmed", 12.5, 1.0),
        ("unknown gyro state 99", 20.0, 1.0),
    ]
    assert log.events("rt_event_unknown") == []


def test_a_board_state_is_logged_as_the_python_links_state_row_once_per_change():
    """#1546: the daemon tells the board's state on each change it reads, and the first STATUS of every connection. The host writes a `state` row
    when the state differs from the last it told: a reconnect into the state the board was in is none."""
    log, m = _machine()
    told = [
        ("off", ["off"] * 6, None),
        ("on", ["on"] * 6, None),
        ("on", ["on"] * 6, None),  # the first STATUS of a new connection, the same state: no row
        ("fault", ["on", "tripped", "on", "on", "on", "on"], "leg 2: stall"),
    ]
    for state, drives, fault in told:
        m.handle_event({"event": "board_state", "state": state, "drives": drives, "fault": fault})
    assert [(e["state"], e["was"], e["drives"], e["fault"]) for e in log.events("state")] == [
        ("off", None, ["off"] * 6, None),
        ("on", "off", ["on"] * 6, None),
        ("fault", "on", ["on", "tripped", "on", "on", "on", "on"], "leg 2: stall"),
    ]
    assert log.events("rt_event_unknown") == []


def test_a_stale_telemetry_frame_that_still_says_up_keeps_the_losss_reason():
    """Telemetry and the link_state report travel apart: a frame sampled before the loss can land after it (#1568)."""
    m = _Linked()  # its latest frame still says up
    m.handle_event({"event": "link_state", "up": False, "lost": True, "reason": "STATUS silence > 300 ms"})
    m.handle_telemetry(_up_frame())
    assert m.lost == "STATUS silence > 300 ms"


def test_a_link_state_up_clears_the_loss():
    m = _Linked()
    m.handle_event({"event": "link_state", "up": False, "lost": True, "reason": "STATUS silence > 300 ms"})
    m.handle_event({"event": "link_state", "up": True, "reason": "connected"})
    assert m.lost is None


@pytest.mark.parametrize(("stamp", "loss"), [(7.0, None), (float("nan"), "stale daemon telemetry")])
def test_dropped_events_hand_the_link_back_to_the_snapshot(stamp: float, loss: str | None) -> None:
    """The dropped event may be the link_state up that ended the loss (#1568): with the reason kept, a healthy link would read lost until
    the next reconnect."""
    m = _Linked(stamp)
    m.handle_event({"event": "link_state", "up": False, "lost": True, "reason": "STATUS silence > 300 ms"})
    m.handle_event({"event": "events_dropped", "dropped": 1})
    assert m.lost == loss


def _up_frame(link_s: float = float("nan"), t_s: float = float("nan")):
    from host.rtclient.protocol import FLAG_LINK_UP, Telemetry

    nan = float("nan")
    return Telemetry(
        t_s=t_s,
        state="on",
        board_state="off",
        mode_kind="pose",
        qok=0,
        flags=FLAG_LINK_UP,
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
        board_now_s=nan,
        board_off_s=nan,
        link_s=link_s,
        relabels=(0,) * 6,
        fw=1,
    )


class _FixedClock(Clock):
    def __init__(self, t: float):
        super().__init__(1.0)
        self.t = t

    def now(self) -> float:
        return self.t


def test_a_health_is_stamped_from_its_link_receipt_so_a_scaled_host_clock_does_not_read_it_in_the_future():
    """SIM: the host clock is link time at a quarter of the wall. The telemetry at host 10.0 was stamped wall 100.0, link 7.0; a HEALTH read
    0.4 wall s later (0.1 link s, host 10.1) maps to 10.4 by the wall offset, in the future, and to 10.1 by the link offset."""
    clk = _FixedClock(10.0)
    log = EventLog(clock=clk)
    m = rt_machine(IDENTITY, clock=clk, log=log)
    m.handle_telemetry(_up_frame(link_s=7.0, t_s=100.0))
    clk.t = 10.1
    m.handle_event(health_frame(1, rx_s=100.4, rx_link_s=7.1))
    ((stamp, _),) = m.health()
    assert stamp == pytest.approx(10.1, abs=1e-9)
    assert m.current_health() is not None


def test_a_health_whose_link_receipt_is_missing_is_kept_untimed():
    clk = _FixedClock(10.0)
    log = EventLog(clock=clk)
    m = rt_machine(IDENTITY, clock=clk, log=log)
    m.handle_telemetry(_up_frame(link_s=clk.now() - 3.0))
    m.handle_event(health_frame(1, rx_s=1000.0, rx_link_s=None))
    ((stamp, _),) = m.health()
    assert stamp is None
    assert m.host_silence() is None


def _fault_text_rows(log: EventLog) -> list[tuple[str, str]]:
    return [(e["state"], e["fault"]) for e in log.events("fault_text")]


def test_a_changed_fault_text_under_the_same_state_is_a_fault_text_row():
    """#1303 (log:fault_text): the G474 rewrites the fault text while the state stays `fault`; each new text is one row, an unchanged one none."""
    log, m = _machine()
    m.handle_event({"event": "board_state", "state": "fault", "drives": ["tripped"] * 6, "fault": "leg 3: crank error"})
    m.handle_event(
        {
            "event": "board_state",
            "state": "fault",
            "drives": ["tripped"] * 6,
            "fault": "leg 3: crank error; leg 1: 0x39 error",
        }
    )
    assert _fault_text_rows(log) == [("fault", "leg 3: crank error; leg 1: 0x39 error")]
    assert [e["fault"] for e in log.events("state")] == ["leg 3: crank error"]


def test_a_fault_text_row_is_capped_at_sixteen_per_state_and_the_count_restarts_on_a_state_change():
    log, m = _machine()
    m.handle_event({"event": "board_state", "state": "fault", "drives": ["tripped"] * 6, "fault": "leg 3: x"})
    for i in range(FAULT_TEXT_ROWS * 3):
        m.handle_event({"event": "board_state", "state": "fault", "drives": ["tripped"] * 6, "fault": f"leg 3: x; {i}"})
    assert len(_fault_text_rows(log)) == FAULT_TEXT_ROWS
    assert _fault_text_rows(log)[-1] == ("fault", f"leg 3: x; {FAULT_TEXT_ROWS - 1}")
    m.handle_event({"event": "board_state", "state": "on", "drives": ["on"] * 6, "fault": None})
    m.handle_event({"event": "board_state", "state": "fault", "drives": ["tripped"] * 6, "fault": "leg 2: y"})
    m.handle_event({"event": "board_state", "state": "fault", "drives": ["tripped"] * 6, "fault": "leg 2: y; more"})
    assert _fault_text_rows(log)[-1] == ("fault", "leg 2: y; more")
    assert len(_fault_text_rows(log)) == FAULT_TEXT_ROWS + 1


def test_the_same_state_with_the_same_fault_text_writes_no_row():
    log, m = _machine()
    for _ in range(3):
        m.handle_event({"event": "board_state", "state": "fault", "drives": ["tripped"] * 6, "fault": "leg 3: x"})
    assert [e["fault"] for e in log.events("state")] == ["leg 3: x"]
    assert _fault_text_rows(log) == []
    assert log.events("rt_event_unknown") == []
