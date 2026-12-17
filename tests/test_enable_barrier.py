"""#242: an energizing verb's Stop window is closed inside its critical section. The reads (the View, the readiness) come before the final Stop
check; between that check and the G474 write there is no I/O; a Stop admitted during the write is answered inline, under the lock. Barrier
tests: the Stop is inserted exactly after the check and exactly after the write, by a hook on the double (no sleeps). Each G474 write records the
function that issued it: the inline stop is `energize_locked` / `begin_enable`, never the command loop's re-stop (`_commands`)."""

from collections.abc import Callable
import inspect
import threading
import time
from typing import Any, cast
from types import MethodType, SimpleNamespace

import numpy as np
import pytest

from host.cranklevel import rigverbs
from host.cranklevel.rigengine import Engine
from host.base.refused import Refused
from host.safety import powerrules, powerview
from host.served import realcmd
from host.served.realsession import Session
from host.session import powerverb
from host.cal import zerogate
from tests.livestub import live_stub, real_live, session_stub, stops_for
from tests.livestub import LeaseStub
from host.base.linkvocab import Status
from tests.machinestub import MachineStub

STOP = {"type": "power", "action": "stop"}
ENABLE = {"type": "power", "action": "enable"}


class Machine(MachineStub):
    """The G474 double: every write is an event, with the function that issued it. `hook(action)` runs after a write (the barrier)."""

    def __init__(self, events, hook=None):
        super().__init__()
        self.events, self.hook, self.state = events, hook, "stopped"

    on_stop: Callable[[], None] | None = None  # a callable run after each stop write (a test's event)

    def power(self, action, leg=None):
        caller = inspect.stack(0)[1].function  # the caller of this write (sys._getframe(1), through the public surface)
        self.events.append(("G474", action, caller))
        self.state = {"enable": "on", "stop": "stopped"}.get(action, self.state)
        if action == "stop" and self.on_stop is not None:
            self.on_stop()
        if self.hook is not None:
            self.hook(action)

    def status(self):
        return Status(np.zeros(6), np.zeros(6), self.state, ("off",) * 6, now=0.0)


def _platform(monkeypatch, events, after_check=None, after_view=None):
    """A platform RealLive whose session is the real Session's power halves bound to a stub, with the View and the rules as reads."""
    lock = threading.RLock()
    machine = Machine(events)
    session = session_stub(host=SimpleNamespace(trim_frozen=False, cal=None, enc=None), machine=machine, mode="idle")
    session.runner.lock = lock
    for name in ("drive_power", "power_rules", "send_power"):
        setattr(session, name, MethodType(getattr(Session, name), session))
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "platform")
    monkeypatch.setattr(powerrules, "check", lambda *a, **k: None)
    monkeypatch.setattr(zerogate, "gate", lambda live_: None)
    monkeypatch.setattr(realcmd, "admit", lambda live, msg, page: True)

    def view(host, _machine, failed=None, lock=None):  # the read: I/O, under R
        events.append(("view",))
        if after_view is not None:
            after_view()
        return powerview.View("off")

    monkeypatch.setattr(powerview, "view", view)
    live = real_live(session, lambda m: None, lease=LeaseStub(holder=1))
    live.vision = None
    live.hold_locked = lambda *a, **k: None
    live.hold_after = lambda *a, **k: None
    live.hold = lambda *a, **k: None
    live.crank = None
    # the Stops run as the command path runs them: a queued Stop is started on its own thread and runs through realcmd (stops_for's
    # defaults run nothing: a queued Stop would never reach the machine)
    live.stops = stops_for(
        live,
        run=lambda msg: realcmd.run(live, None, msg),
        start=lambda fn: threading.Thread(target=fn, daemon=True).start(),
    )
    live.admitted_epoch = lambda: epoch_of(live)
    real_check = live.stops.check

    def check(epoch):
        events.append(("check",))
        real_check(epoch)
        if after_check is not None:
            after_check(live)

    live.stops.check = check
    return live, machine


def epoch_of(live) -> int:
    return live.stops.epoch


def _stop_now(live, machine) -> None:
    """A Stop admitted and its G474 stop written, in the caller's thread (the barrier)."""
    live.stops.admit("stop", "stop", True, STOP, frozenset())
    live.stops.give_token()
    machine.power("stop")


def _g474(events) -> list:
    """(action, the function that issued the write) of each G474 write, in order."""
    return [(e[1], e[2]) for e in events if e[0] == "G474"]


def _after(events, mark) -> list:
    i = events.index(mark)
    return events[i + 1 :]


def test_a_stop_after_the_check_leaves_the_drives_stopped_with_the_inline_stop_under_the_lock(monkeypatch):
    events: list = []
    fired = []

    def after_check(live):
        if not fired:
            fired.append(1)
            _stop_now(live, machine)

    live, machine = _platform(monkeypatch, events, after_check=after_check)
    powerverb.power(live, ENABLE)
    g = _g474(events)
    assert [a for a, _ in g] == ["stop", "enable", "stop"], g
    assert g[1] == ("enable", "send_power") and g[2] == ("stop", "energize_locked"), (
        f"the inline stop is not in the helper: {g}"
    )
    assert machine.state == "stopped"
    assert not any(e[0] == "view" for e in _after(events, ("check",))), (
        "an I/O read between the final check and the write (#242)"
    )


def test_a_stop_during_the_view_read_refuses_the_enable_before_any_write(monkeypatch):
    events: list = []
    fired = []

    def after_view():
        if not fired:
            fired.append(1)
            live_ref[0].stops.admit("stop", "stop", True, STOP, frozenset())
            live_ref[0].stops.give_token()

    live_ref: list = []
    live, machine = _platform(monkeypatch, events, after_view=after_view)
    live_ref.append(live)
    with pytest.raises(ValueError, match="Stop"):
        powerverb.power(live, ENABLE)
    assert [e for e in events if e[0] == "G474"] == [], (
        "the Enable reached the G474 after a Stop admitted during its read"
    )


def test_a_stop_after_the_write_is_stopped_inline_and_the_command_loop_is_not_needed(monkeypatch):
    events: list = []
    fired = []

    def hook(action):  # the barrier: exactly after the enable's write
        if action == "enable" and not fired:
            fired.append(1)
            _stop_now(live_ref[0], machine)

    live_ref: list = []
    live, machine = _platform(monkeypatch, events)
    machine.hook = hook
    live_ref.append(live)
    powerverb.power(live, ENABLE)
    g = _g474(events)
    assert g[0] == ("enable", "send_power"), g
    after = g[1:]
    assert after and after[0] == ("stop", "_stop_now"), f"the first write after the enable is not the Stop: {g}"
    assert ("stop", "energize_locked") in after, f"no inline stop from the helper: {g}"
    assert all(a == "stop" for a, _ in after), f"the drives were energized after the stop: {g}"
    assert machine.state == "stopped"


def test_the_command_path_stop_inside_the_enable_window_is_answered_inline(monkeypatch):
    """The real command path: the Enable is queued and dequeued by the command loop; inside its critical section (after the check) a Stop is
    admitted through `live.command` (its G474 stop goes out on its own thread, before R, and waits behind R); the barrier returns once that
    stop is written. The enable's write and the inline stop follow under R; the loop's re-stop (`_commands`) is not what closes the window."""
    events: list = []
    stop_written = threading.Event()
    fired = []
    live_ref: list = []

    def after_check(live):
        if not fired:
            fired.append(1)
            live.command(STOP, 2)  # the Stop comes in through the command path
            stop_written.wait(5.0)  # the barrier: its G474 stop has gone out (its thread then waits behind R)

    live, machine = _platform(monkeypatch, events, after_check=after_check)
    live_ref.append(live)
    machine.on_stop = stop_written.set
    assert live.command(ENABLE, 1) is True
    loop = threading.Thread(target=live.commands_body, daemon=True)
    loop.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and ("G474", "stop", "energize_locked") not in events:
        time.sleep(0.005)
    live.stop_loops()
    loop.join(3.0)
    g = _g474(events)
    assert ("enable", "send_power") in g, f"the enable was not written: {events}"
    enable_at = g.index(("enable", "send_power"))
    assert g[enable_at + 1] == ("stop", "energize_locked"), f"no inline stop right after the enable's write: {g}"
    assert machine.state == "stopped", g


def _crank(monkeypatch, events, after_check=None, after_write=None):
    """The crank rig's real begin_enable on a minimal engine: the View read (powerview.crank) is the read before the check."""
    machine = Machine(events)
    real_check = {}

    def check_stop(epoch):
        events.append(("check",))
        real_check["fn"](epoch)
        if after_check is not None:
            after_check()

    live = live_stub(
        stops=None, vision=None, session=SimpleNamespace(host=SimpleNamespace(trim_frozen=False, cal=None, enc=None))
    )
    eng = SimpleNamespace(
        machine="emu:crank",
        m=machine,
        clock=SimpleNamespace(now=lambda: 0.0),
        stop_pending=lambda: False,
        enabling=None,
        task=None,
        held_deg=None,
        log=lambda *a, **k: None,
        ramp_deg=None,
        c_deg=None,
        tails=None,
        release_pending=False,
    )
    eng.stopped_since = MethodType(Engine.stopped_since, eng)
    eng.begin_enable = MethodType(Engine.begin_enable, eng)
    eng.check_stop = check_stop
    stops = stops_for(live)
    real_check["fn"] = stops.check
    eng.check_stop = check_stop
    live.stops = stops
    eng.epoch = stops.epoch
    monkeypatch.setattr(rigverbs.powerview, "crank", lambda e, _now: events.append(("view",)))
    monkeypatch.setattr(powerrules, "check", lambda *a, **_k: None)
    if after_write is not None:
        machine.hook = after_write
    return eng, live, machine


def test_crank_a_stop_after_the_check_is_stopped_inline(monkeypatch):
    events: list = []
    fired = []
    holder: dict = {}

    def after_check():
        if not fired:
            fired.append(1)
            holder["live"].stops.admit("stop", "stop", True, STOP, frozenset())
            holder["live"].stops.give_token()
            holder["eng"].m.power("stop")

    eng, live, machine = _crank(monkeypatch, events, after_check=after_check)
    holder.update(live=live, eng=eng)
    epoch = live.stops.epoch
    with pytest.raises(Refused, match="stopped again"):
        rigverbs.crank_power(cast(Any, eng), "enable", None, epoch)
    g = _g474(events)
    assert [a for a, _ in g] == ["stop", "enable", "stop"], g
    assert g[1] == ("enable", "begin_enable") and g[2] == ("stop", "begin_enable"), g
    assert machine.state == "stopped"
    assert not any(e[0] == "view" for e in _after(events, ("check",))), (
        "an I/O read between the final check and the write (#242)"
    )


def test_crank_a_stop_after_the_write_is_stopped_inline(monkeypatch):
    events: list = []
    holder: dict = {}
    fired = []

    def after_write(action):
        if action == "enable" and not fired:
            fired.append(1)
            holder["live"].stops.admit("stop", "stop", True, STOP, frozenset())
            holder["live"].stops.give_token()
            holder["eng"].m.power("stop")

    eng, live, machine = _crank(monkeypatch, events, after_write=after_write)
    holder.update(live=live, eng=eng)
    with pytest.raises(Refused, match="stopped again"):
        rigverbs.crank_power(cast(Any, eng), "enable", None, live.stops.epoch)
    g = _g474(events)
    assert g[0] == ("enable", "begin_enable") and ("stop", "begin_enable") in g[1:], g
    assert all(a == "stop" for a, _ in g[1:]), f"energized after the stop: {g}"
    assert machine.state == "stopped"
