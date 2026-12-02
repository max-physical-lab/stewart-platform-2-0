"""Round 20 #231: a fatal end after an orderly shutdown still reaches FATAL_EXIT (launchd restarts the server); the orderly close runs once."""

import time

from host.served import reallive
from tests.livestub import double_live


def test_a_fatal_end_after_an_orderly_shutdown_still_exits(monkeypatch):
    calls = []
    monkeypatch.setattr(reallive, "FATAL_EXIT", lambda: calls.append("exit"))
    live = double_live(lambda msg: None)
    live.shutdown()  # the orderly close (once)
    assert calls == [], "an orderly shutdown is not a fatal exit"
    live.end.die("the test says so")
    deadline = time.monotonic() + 3.0
    while not calls and time.monotonic() < deadline:
        time.sleep(0.01)
    assert calls == ["exit"], "a fatal end after the orderly shutdown skipped FATAL_EXIT (#231)"
