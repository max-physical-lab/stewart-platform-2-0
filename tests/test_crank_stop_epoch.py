"""A crank-level start (script, move, stream, recover) that was admitted before a Stop does not run after it, even when it waited on the
crank's lock while the Stop took that lock first (host/served/reallive.py `check_stop`, under the same lock as the engine's verb).
The handlers are the real ones (host/session/scriptverb.py, host/served/realcmd.py move, host/session/streamverb.py,
host/session/powerverb.py recover); the engine is a recorder. The thread-local epoch is set as `_run` sets it for a dequeued command."""

from __future__ import annotations

import threading
import time

import pytest

from host.safety import recover as recover_mod
from tests.livestub import CommandEpoch, double_live, session_stub
from host.served import realcmd
from host.session import powerverb, scriptverb, streamverb


class FakeCrank:
    def __init__(self):
        self.lock = threading.RLock()
        self.note = ""
        self.calls: list = []

    def settle_refusal(self) -> None:  # (the Engine's refusal for a zero not saved: never here)
        return None

    def settle_trim(self) -> bool:  # (the Engine's Stop writer: no trim ramp here)
        return False

    def start_run(self, args, epoch=0):
        self.calls.append(("run",))
        return "run"

    def start_move(self, legs, th, speed, epoch=0):
        self.calls.append(("move",))

    def stream_target(self, th, epoch=0, omega=None):
        self.calls.append(("stream",))

    def installed(self, epoch):  # (the crank choke: the fake installs nothing)
        return None

    def script_stop_state(self, why):
        self.calls.append(("stop",))
        return True, (lambda: None)  # (something drove: the Stop is answered, not refused; no I/O here)


def _live(crank):
    """A RealLive on the crank rig, and the command thread-local its tests drive (`cmd.epoch`: the epoch the command was admitted under)."""
    cmd = CommandEpoch()
    live = double_live(lambda msg: None, cmd=cmd)
    live.crank, live.stops.epoch = crank, 0
    live.session = session_stub()  # (a served crank rig has a session: the driving gate reads its machine)
    return live, cmd


CASES = {
    "script": (lambda live: scriptverb.script(live, 2, {"type": "script", "name": "arrive"}), ("run",)),
    "move": (lambda live: realcmd.move(live, 2, {"type": "move", "target": 0.0, "speed": 0.5}), ("move",)),
    "stream": (lambda live: streamverb.stream(live, 2, {"type": "stream", "target": [1.0] * 6}), ("stream",)),
    "recover": (lambda live: powerverb.power(live, {"type": "power", "action": "recover"}), ("recover",)),
}


@pytest.fixture
def crank(monkeypatch):
    c = FakeCrank()
    monkeypatch.setattr(recover_mod, "begin", lambda eng: c.calls.append(("recover",)))
    return c


@pytest.mark.parametrize("which", sorted(CASES))
def test_a_start_admitted_before_a_stop_does_not_run_after_it(crank, which):
    call, started = CASES[which]
    live, cmd = _live(crank)
    out: dict = {}

    def admitted_start():
        cmd.epoch = 0  # admitted at epoch 0 (`_run` sets it for the dequeued command)
        try:
            call(live)
        except ValueError as e:
            out["why"] = str(e)

    crank.lock.acquire()  # the Stop takes the lock first
    t = threading.Thread(target=admitted_start, daemon=True)
    t.start()
    time.sleep(0.1)  # the start is waiting on the lock
    live.stops.epoch += 1  # the Stop is admitted after the start
    try:
        scriptverb.stop_script(live, 3, {"type": "stopScript"})
    finally:
        crank.lock.release()
    t.join(5)
    assert "a Stop came" in out.get("why", ""), out
    assert started not in crank.calls and ("stop",) in crank.calls


@pytest.mark.parametrize("which", sorted(CASES))
def test_a_start_admitted_after_a_stop_runs(crank, which):
    call, started = CASES[which]
    live, cmd = _live(crank)
    live.stops.epoch = 1
    cmd.epoch = 1
    call(live)
    assert started in crank.calls


def test_a_dry_move_starts_nothing_and_is_not_refused_by_a_later_stop(crank, monkeypatch):
    live, cmd = _live(crank)
    cmd.epoch = 0
    live.stops.epoch = 1
    monkeypatch.setattr(crank, "move_plan", lambda legs, th, speed: (None, None, 1.0), raising=False)
    realcmd.move(live, 2, {"type": "move", "target": 0.0, "speed": 0.5, "dry": True})
    assert crank.calls == [] and crank.note.startswith("planned")
