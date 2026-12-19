"""host/rtclient/machine.py: the daemon's steady-CONFIG outcomes (`config_reply`) and any event this host does not know are logged,
never dropped (#1278, rule 13)."""

from host.base.clock import Clock
from host.link.calmodel import IDENTITY
from host.base.eventlog import EventLog
from tests.rtstub import rt_machine


def _machine():
    clk = Clock(1.0)
    log = EventLog(clock=clk)
    return log, rt_machine(IDENTITY, clock=clk, log=log)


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


def test_a_tube_exit_is_logged_with_its_pose_and_distance():
    """#1539: the daemon's pose filter stood outside the error ball of the certified stream targets: one row per excursion, never dropped."""
    log, m = _machine()
    pose = [1.0, 2.0, 3.0, 0.5, -0.5, 0.25]
    m.handle_event({"event": "tube_exit", "pose": pose, "dist_mm": 2.75})
    [e] = log.events("rt_tube_exit")
    assert (e["pose"], e["dist_mm"]) == (pose, 2.75)
    assert log.events("rt_event_unknown") == []


def test_a_board_state_is_logged_as_the_python_links_state_row_once_per_change():
    """#1546: the daemon tells the board's state on each change it reads, and the first STATUS of every connection. The host writes the Python
    link's row (host/link/faulttext.py `log`) when the state differs from the last it told: a reconnect into the state the board was in is none."""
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
