"""#228 on the real command path: a platform Enable is admitted, dequeued by the command loop and waits for the runner's lock (a zero holds
it); a Stop is admitted and its G474 stop goes out; once the lock frees, the Enable must be refused under it. Nothing reaches the G474 as an
enable after the stop, and the final state is stopped. No re-stop from the command loop is relied on: the Enable's refusal alone does it."""

import threading
from types import MethodType, SimpleNamespace

import numpy as np
import pytest

from host.safety import powerrules, powerview
from host.served import realcmd
from host.served.realsession import Session
from host.session import powerverb
from host.cal import zerogate
from tests.livestub import real_live, session_stub
from tests.waiting import wait_until
from tests.livestub import LeaseStub
from host.base.linkvocab import Status
from tests.machinestub import MachineStub


class _Machine(MachineStub):
    def __init__(self):
        super().__init__()
        self.sent: list[tuple[str, object]] = []

    def power(self, action, leg=None):
        self.sent.append((action, leg))

    def status(self):
        return Status(
            np.zeros(6), np.zeros(6), "stopped" if not self.sent or self.sent[-1][0] != "enable" else "on", now=0.0
        )


def _marking(real_power, action: str, entered: threading.Event, finished: threading.Event):
    """powerverb.power as the command loop's dispatch reaches it: the Enable's entry is its dequeue, its exit is its end (other actions pass)."""

    def marked(live_, msg):
        if msg.get("action") != action:
            return real_power(live_, msg)
        entered.set()
        try:
            return real_power(live_, msg)
        finally:
            finished.set()

    return marked


@pytest.mark.parametrize("action", ["enable"])
def test_a_platform_enable_dequeued_before_a_stop_never_reaches_the_g474_on_the_real_path(monkeypatch, action):
    lock = threading.RLock()
    machine = _Machine()
    session = session_stub(host=SimpleNamespace(trim_frozen=False, cal=None, enc=None), machine=machine, mode="idle")
    session.runner.lock = lock
    for name in ("drive_power", "power_rules", "send_power"):  # (the energizing verbs call the halves)
        setattr(session, name, MethodType(getattr(Session, name), session))
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "platform")
    monkeypatch.setattr(
        powerview,
        "view",
        lambda host, machine, failed=None, lock=None: (
            (lock is None or (lock.acquire(), lock.release())) and powerview.View("off")
        ),
    )
    monkeypatch.setattr(powerrules, "check", lambda *a, **k: None)
    monkeypatch.setattr(zerogate, "gate", lambda live_: None)
    monkeypatch.setattr(realcmd, "admit", lambda live, msg, page: True)
    entered, finished = threading.Event(), threading.Event()
    monkeypatch.setattr(powerverb, "power", _marking(powerverb.power, action, entered, finished))
    answers: list = []
    live = real_live(session, answers.append, lease=LeaseStub(holder=1))
    live.vision = None
    live.hold_locked = lambda *a, **k: None
    live.hold_after = lambda *a, **k: None
    live.hold = lambda *a, **k: None
    live.crank = None
    held, zero_gate = threading.Event(), threading.Event()

    def zero():  # a zero holds the runner's lock until released
        with lock:
            held.set()
            zero_gate.wait(5.0)

    threading.Thread(target=zero, daemon=True).start()
    wait_until(held.is_set, 5, "the zero never took the runner's lock")
    enable = {"type": "power", "action": action}
    assert live.command(enable, 1) is True  # admitted (epoch 0) and queued
    loop = threading.Thread(target=live.commands_body, daemon=True)
    loop.start()  # the command loop dequeues the Enable: it waits for R inside powerverb
    wait_until(entered.is_set, 5, "the command loop never dequeued the Enable")
    assert live.command({"type": "power", "action": "stop"}, 1) is True  # the Stop comes after the Enable was dequeued
    wait_until(
        lambda: any(a == "stop" for a, _ in machine.sent), 5, "the Stop's G474 stop never went out"
    )  # its hold waits for R
    zero_gate.set()  # R frees: the Enable runs its check under R
    wait_until(finished.is_set, 5, "the Enable did not finish once R freed")
    live.stop_loops()
    loop.join(3.0)
    sent = machine.sent
    stop_at = next((i for i, (a, _) in enumerate(sent) if a == "stop"), None)
    assert stop_at is not None, f"the Stop did not reach the G474: {sent}"
    assert not [a for a, _ in sent[stop_at + 1 :] if a == action], f"{action} reached the G474 after the Stop: {sent}"
    assert sent[-1][0] == "stop", f"the final state is not stopped: {sent}"


def test_the_h5_enable_admitted_before_a_stop_never_reaches_the_g474(monkeypatch):
    """#228: the H5 recording's Enable (calrecord.h5, an off machine) is checked under R like the power verbs: a Stop admitted after the
    command refuses it before the G474 hears an enable."""
    from host.calrun import calrecord
    from tests.livestub import stops_for

    lock = threading.RLock()
    machine = _Machine()
    session = session_stub(
        host=SimpleNamespace(trim_frozen=False, cal=None, enc=None, lost=None),
        machine=machine,
        mode="idle",
        status=lambda: SimpleNamespace(state="off", q=[0.0] * 6, drives=[]),
    )
    session.runner.lock = lock
    for name in ("drive_power", "power_rules", "send_power"):  # (the energizing verbs call the halves)
        setattr(session, name, MethodType(getattr(Session, name), session))
    monkeypatch.setattr(powerview, "view", lambda host, machine, failed=None, lock=None: powerview.View("off"))
    monkeypatch.setattr(powerrules, "check", lambda *a, **k: None)
    monkeypatch.setattr(zerogate, "gate", lambda live_: None)
    live = real_live(session, lambda m: None, lease=LeaseStub(holder=1))
    live.vision = None
    live.stops = stops_for(live)
    epoch = live.stops.epoch  # the H5 command is admitted here
    live.admitted_epoch = lambda: epoch
    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # a Stop comes after it
    live.stops.give_token()
    with pytest.raises(ValueError, match="Stop"):
        calrecord.h5(live, 1, {"type": "calrun", "action": "record"})
    assert [a for a, _ in machine.sent if a == "enable"] == [], (
        f"the H5 Enable reached the G474 after a Stop: {machine.sent}"
    )
