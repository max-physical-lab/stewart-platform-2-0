"""#1117 on the hold that ends a move: a verdict that cannot be read does not skip what the hold does after it (the trial's finish, the recording's
save, the idle park's pin), and what the pin says of `park` is what the driving gate does (host/cal/zerogate.py drive_gate)."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realmodes, realmove, reallive
from tests.livestub import real_live, session_stub


def _live(monkeypatch, log: list):
    live: Any = real_live(None, lambda m: None)
    go: Any = object.__new__(realmove.Go)
    go.park = False
    live.session = session_stub(
        host=SimpleNamespace(ticks=(), mode=go, setpoint=None, t=1.0, trim=None),
        runner=SimpleNamespace(
            lock=threading.RLock(),
            since=lambda mark: {"overruns": 0, "ticks": 1},
            mark=lambda: 0,
            clock=SimpleNamespace(now=lambda: 2.0),
        ),
        mode="move",
        log=SimpleNamespace(add=lambda kind, **f: log.append(kind)),
    )
    live.spec = SimpleNamespace(kind="real")
    live.trials.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
    live.trials.mark, live.trials.sig = 0, "sig"
    return live


@pytest.mark.parametrize("error", [ValueError, RuntimeError, OSError, AssertionError], ids=lambda e: e.__name__)
def test_an_unreadable_move_verdict_does_not_skip_the_rest_of_the_hold(monkeypatch, error):
    def unread(s, go):
        raise error("the verdict could not be read")

    monkeypatch.setattr(realmove, "ended", unread)
    finished: list[int] = []
    monkeypatch.setattr(realmodes, "start_finisher", lambda live, fn: finished.append(1))
    pins: list[str] = []
    log: list[str] = []
    live = _live(monkeypatch, log)
    live.idle = SimpleNamespace(pin=pins.append, moved=None)
    reallive.RealLive.hold(cast(Any, live), why="stopped by the page")
    assert finished == [1], "the trial's finish was skipped"
    assert len(pins) == 1 and "stale" in pins[0], pins
    assert "move_end_unread" in log


def test_what_the_pin_says_of_park_is_what_the_gate_refuses():
    pins: list[str] = []
    realmove.pin_unfinished(SimpleNamespace(pin=pins.append), {"outcome": "short", "t": 1.0})
    said = pins[0]
    assert "short" in said and "park" in said
    for cause in ("doubted zero", "Enable hold", "stalled host"):
        assert cause in said, f"{cause!r} is a cause the driving gate refuses a move for, and the pin does not say it"
