"""Stop admission orders requests and prevents stale work from thawing the platform trim."""

from __future__ import annotations

import threading
import time


from tests.machinestub import MachineStub


class _Machine(MachineStub):
    def __init__(self, sent: list):
        super().__init__()
        self.sent = sent

    def power(self, action: str, leg: int | None = None):
        self.sent.append((action, time.monotonic()))


def test_a_stop_script_holds_a_pending_token_until_its_state_is_applied_so_a_drive_is_refused_meanwhile(monkeypatch):
    """Round 10 (d): stopScript takes the same pending token as a power Stop (every Stop does). A drive admitted after it and before its state
    applies is refused (the trim's thaw would otherwise run before the trailing hold re-freezes); the token is given back once applied."""
    from host.contract.verbtable import VERBS as verbs
    from host.served import realcmd
    from tests.livestub import double_live

    gate = threading.Event()
    said: list[dict] = []
    live = double_live(
        said.append, body={"run_command": lambda self, page, msg: (gate.wait(2.0), None)[1]}
    )  # the Stop's state: applied when the test sets the gate
    live.policy = verbs.policy_for("real")
    live.vision = None
    monkeypatch.setattr(realcmd, "admit", lambda live_, msg, page: True)
    assert live.command({"type": "stopScript"}, page=1) is True
    assert live.stops.pending() is True, "a stopScript took no pending token"
    assert live.command({"type": "script", "action": "run"}, page=2) is False, (
        "a drive was admitted while the stopScript's state was pending"
    )
    gate.set()
    deadline = time.monotonic() + 2.0
    while live.stops.pending() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert live.stops.pending() is False, "the stopScript's token was not given back once its state was applied"
