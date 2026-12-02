"""A batch of Stops (host/served/reallive.py `_stop_soon`, `_stop_loop`) runs every message in it: a power stop (the E-stop) is never dropped
behind a script's stop, whichever came first, and every refusal is said to the page that sent it. The realcmd run is a recorder here, so
the batching is the real one."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

from host.contract import verbs
from host.served import reallive

STOP_SCRIPT = {"type": "stopScript"}
POWER_STOP = {"type": "power", "action": "stop"}


def _live(monkeypatch, refuse: dict | None = None, gate: threading.Event | None = None):
    """A RealLive with only what the stop path touches. `refuse`: (type, action) -> the refusal's words; `gate`: the first run waits for it."""
    ran: list = []
    said: list = []
    refuse = refuse or {}

    def fake_run(live, page, msg):
        if gate is not None and not ran:
            gate.wait(5)
        ran.append((page, msg["type"], msg.get("action")))
        if (msg["type"], msg.get("action")) in refuse:
            raise ValueError(refuse[(msg["type"], msg.get("action"))])

    monkeypatch.setattr(reallive.realcmd, "run", fake_run)
    monkeypatch.setattr(reallive.realcmd, "refused", lambda msg, why, page: {"type": "refused", "to": page, "re": msg["type"], "message": why})
    live: Any = object.__new__(reallive.RealLive)
    live._out, live.policy, live._stopped_here, live._stop_epoch = said.append, verbs.policy_for("real"), set(), 0
    live._stops, live._stopping, live._stop_waiting = threading.Lock(), False, []
    return live, ran, said


def test_a_power_stop_behind_a_script_stop_runs_too(monkeypatch):
    live, ran, said = _live(monkeypatch, refuse={("stopScript", None): "Stop: no script is running"})
    live._stop_waiting, live._stopping = [(1, STOP_SCRIPT), (2, POWER_STOP)], True
    live._stop_loop()
    assert ran == [(1, "stopScript", None), (2, "power", "stop")], "the E-stop is never the one dropped"
    assert said == [{"type": "refused", "to": 1, "re": "stopScript", "message": "Stop: no script is running"}]


def test_a_script_stop_behind_a_power_stop_runs_too(monkeypatch):
    live, ran, said = _live(monkeypatch)
    live._stop_waiting, live._stopping = [(2, POWER_STOP), (1, STOP_SCRIPT)], True
    live._stop_loop()
    assert ran == [(2, "power", "stop"), (1, "stopScript", None)] and said == []


def test_a_refusal_of_any_stop_in_a_batch_is_said_to_its_own_page(monkeypatch):
    live, ran, said = _live(monkeypatch, refuse={("power", "stop"): "the G474 did not answer"})
    live._stop_waiting, live._stopping = [(1, STOP_SCRIPT), (2, POWER_STOP)], True
    live._stop_loop()
    assert [m for m in said if m["to"] == 2] == [{"type": "refused", "to": 2, "re": "power", "message": "the G474 did not answer"}]
    assert ran == [(1, "stopScript", None), (2, "power", "stop")]


def test_duplicate_stops_each_run_and_each_page_is_answered(monkeypatch):
    live, ran, said = _live(monkeypatch, refuse={("stopScript", None): "Stop: no script is running"})
    live._stop_waiting, live._stopping = [(1, POWER_STOP), (2, STOP_SCRIPT), (3, POWER_STOP), (4, STOP_SCRIPT)], True
    live._stop_loop()
    assert [r[0] for r in ran] == [1, 2, 3, 4]
    assert [m["to"] for m in said] == [2, 4]


def test_a_non_stop_command_in_a_batch_is_run_and_answered(monkeypatch):
    live, ran, said = _live(monkeypatch, refuse={("calrun", "job.start"): "busy"})
    live._stop_waiting, live._stopping = [(5, {"type": "calrun", "action": "job.start"}), (1, POWER_STOP)], True
    live._stop_loop()
    assert ran == [(5, "calrun", "job.start"), (1, "power", "stop")]
    assert said == [{"type": "refused", "to": 5, "re": "calrun", "message": "busy"}]


def test_stops_commanded_while_a_run_is_on_join_its_batch_and_all_run(monkeypatch):
    """`command` (the real admit and queue) during a stop run: both Stops are queued for the same batch, which the run takes next."""
    live, ran, said = _live(monkeypatch, refuse={("stopScript", None): "Stop: no script is running"})
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live, msg, page: True)
    live.inbox, live._wake, live._stopping = SimpleNamespace(put=lambda page, msg: []), threading.Event(), True
    assert live.command(STOP_SCRIPT, 1) is True and live.command(POWER_STOP, 2) is True
    assert len(live._stop_waiting) == 2, "one batch, no second thread"
    live._stop_loop()
    assert ran == [(1, "stopScript", None), (2, "power", "stop")]
    assert said == [{"type": "refused", "to": 1, "re": "stopScript", "message": "Stop: no script is running"}]
