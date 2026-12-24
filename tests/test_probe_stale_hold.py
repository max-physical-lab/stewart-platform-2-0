"""Probe, not for main: the watchdog decides under the runner's lock and holds after it let it go. Here a second trial is installed in between
(a start that waited for the lock through the pass that saw the first trial's time run out)."""

import pytest

from host.served import realhold, realsessionrec
from host.session.host import Hold
from tests.test_run_replaced import TRIAL, Served


@pytest.fixture
def served(monkeypatch, tmp_path):
    return Served(monkeypatch, tmp_path)


@pytest.mark.parametrize("why", ["time up", "lease lost"])
def test_a_start_that_waited_for_the_pass_that_ends_the_first_trial_stands(served, monkeypatch, why):
    live = served.live
    served.trial("one")
    monkeypatch.setattr(realhold, "mode_state", lambda live_, h: (1, why == "lease lost", h.mode, False, False, why == "time up", False))
    monkeypatch.setattr(realhold, "_recovery_hold_locked", lambda *a: (None, None))
    monkeypatch.setattr(realhold, "_new_trip", lambda run: None)
    monkeypatch.setattr(realhold, "daemon_dropped", lambda *a: None)
    monkeypatch.setattr(realhold, "_level_first", lambda s, mt, lost, running, over: (lost, over))
    monkeypatch.setattr(realhold, "broken", lambda *a, **k: None)
    monkeypatch.setattr(realhold, "_journal_unjudged", lambda *a: None)
    monkeypatch.setattr(realsessionrec, "watch", lambda live_: None)
    live.session.runner.command_age = type("A", (), {"take": staticmethod(lambda m: None)})()
    live.session.drive_hold = type("D", (), {"watch": staticmethod(lambda *a: None)})()
    real, came = live.hold, []

    def hold(*a, **k):
        if not came:
            came.append(1)
            served.trial("two")
        return real(*a, **k)

    monkeypatch.setattr(live, "hold", hold)
    realhold.watch(live)
    print("PROBE stale hold", why, served.ends, "said", [m.get("message") for m in served.said if m.get("type") == "error"])
    assert came
    assert served.ends == [("one", "verdict", TRIAL), ("one", "tape", TRIAL)]
    assert not isinstance(live.session.host.mode, Hold) and served.tapped() == "two"
