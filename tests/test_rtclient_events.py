"""host/rtclient/machine.py: the daemon's steady-CONFIG outcomes (`config_reply`) and any event this host does not know are logged,
never dropped (#1278, rule 13)."""

from pathlib import Path

from host.link.calmodel import IDENTITY
from host.link.linkio import Clock
from host.link.linklog import EventLog
from host.rtclient.machine import RtMachine


def _machine():
    clk = Clock(1.0)
    log = EventLog(clock=clk)
    return log, RtMachine("/dev/null", IDENTITY, Path("sp2-daemon"), clock=clk, log=log)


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
