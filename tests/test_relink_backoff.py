"""The relink's pace (host/served/relink.py Pace, #398): looks are free and fixed (LOOK); full opens that failed
expensively (the G474 answers but its drives give no read: motor power off) are spaced by a gap that doubles up to SLOW_CAP, whatever
cheap failures come between; an emulator still starting is paced as a look. The reason the pages see says when the next try is.
An open that fails for a reason the relink does not name (#403) is paced as a full open, and the thread goes on. Broken variants: a gap
reset by a cheap failure (unread and no_board alternating opened every ~2 s), a restarting emulator paced as an expensive failure, a
SpaceError out of the open ending the thread. Pure: the open and the session are fakes."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from host.machine.absent import AbsentMachine
from host.served import relink as relink_mod
from host.link.linkio import LinkError, PortOpenError
from host.served.relink import LOOK, RESTART_TRIES, SLOW_CAP, Pace, Relink
from host.session import machsel
from host.session.ready import NotReady
from space.runtime import SpaceError

SPEC = machsel.MachineSpec("emu", None, None)


def waits(costly: list[bool]) -> list[float]:
    p, now, out = Pace(), 0.0, []
    for c in costly:
        w = p.failed(c, now)
        out.append(w)
        now += w
    return out


def test_looks_are_a_fixed_short_period():
    assert waits([False] * 6) == [LOOK] * 6


def test_expensive_failures_double_up_to_the_long_cap():
    w = waits([True] * 12)
    assert w[:6] == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0] and w[-1] == SLOW_CAP


def test_a_cheap_failure_between_does_not_reset_the_gap_between_full_opens():
    p, now, opens = Pace(), 0.0, []
    for i in range(16):  # a flaky port: the device there (an open that fails expensively), then gone (a look), in turn
        if i % 2 == 0:
            now += p.until_open(now)  # (the loop waits this out before opening)
            opens.append(now)
            now += p.failed(True, now)
        else:
            now += p.failed(False, now)
    gaps = [b - a for a, b in zip(opens, opens[1:], strict=False)]
    assert gaps == sorted(gaps) and gaps[-1] >= 64.0  # doubling, not one open every couple of seconds


class Halt:
    """The relink's halt event: records each wait, moves the fake clock by it, and stops after `n` of them."""

    def __init__(self, n: int, clock: list[float], stopped: list | None = None):
        self.n, self.waited, self.clock, self.stopped = n, [], clock, stopped  # stopped: set (non-empty) once stop() came

    def wait(self, w: float) -> bool:
        self.waited.append(w)
        self.clock[0] += w
        return len(self.waited) > self.n

    def is_set(self) -> bool:
        return bool(self.stopped)

    def set(self) -> None:
        pass


def _loop(monkeypatch, fails, machine, n: int = 9):
    """Relink.run against an open that raises `fails()` each try -> (the halt's waits, the opens' times)."""
    live = SimpleNamespace(session=SimpleNamespace(machine=machine), opening=None, retry_pending_release=lambda: None)
    clock = [0.0]
    monkeypatch.setattr(relink_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)
    opens = []

    def opened(spec, opening):
        opens.append(clock[0])
        raise fails()

    monkeypatch.setattr(relink_mod.Session, "opened", opened)
    r = Relink(live, SPEC)
    halt = Halt(n, clock)
    r.halt = halt  # type: ignore[assignment]  # (a recorder in the Event's place: the waits are what is under test)
    r.run()
    return halt.waited, opens


def test_the_loop_spaces_full_opens_and_says_when_it_tries_again(monkeypatch):
    machine = AbsentMachine("motor power off", "unread", [0, 1, 2, 3, 4, 5])
    waited, opens = _loop(monkeypatch, lambda: NotReady("legs [0..5] give no read", [0, 1, 2, 3, 4, 5]), machine)
    assert waited == [1.0, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0, 256.0]  # (the first: before the first try)
    assert machine.reason()[0] == "unread" and machine.why.endswith("(next try in 256 s)")
    assert [b - a for a, b in zip(opens, opens[1:], strict=False)] == waited[1 : len(opens)]  # (each open follows the gap its predecessor set)


def test_a_restarting_emulator_is_paced_as_a_look(monkeypatch):
    machine = AbsentMachine("starting", "restarting", [])
    waited, _ = _loop(monkeypatch, lambda: LinkError("no answer yet"), machine, n=RESTART_TRIES)
    assert waited == [1.0] * 5  # (its first RESTART_TRIES tries: looks)
    assert machine.reason()[0] == "restarting"


def test_an_unnamed_failure_does_not_end_the_relink(monkeypatch, caplog):
    machine = AbsentMachine("motor power off", "unread", [])
    waited, opens = _loop(monkeypatch, lambda: SpaceError("the motion space is stale"), machine, n=5)
    assert len(opens) == 5 and waited == [1.0, 1.0, 2.0, 4.0, 8.0, 16.0]  # every try made, paced as full opens
    assert machine.why.startswith("the motion space is stale") and "does not name" in caplog.text


@pytest.mark.parametrize("cause", sorted(relink_mod.EXPENSIVE))
def test_the_expensive_causes_are_causes_the_pages_know(cause):
    from host.machine.absent import CAUSES

    assert cause in CAUSES


def test_a_try_stopped_while_it_opened_leaves_the_hubs_session_alone(monkeypatch):
    machine = AbsentMachine("motor power off", "unread", [0, 1, 2, 3, 4, 5])
    live = SimpleNamespace(session=SimpleNamespace(machine=machine), opening=None, retry_pending_release=lambda: None)
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)
    r = Relink(live, SPEC)
    stopped: list[int] = []
    halt = Halt(9, [0.0], stopped)

    def opened(spec, opening):
        stopped.append(1)  # stop() came during this open (the hub demoted: its session is another relink's now)
        raise NotReady("legs [0..5] give no read", [0, 1, 2, 3, 4, 5])

    monkeypatch.setattr(relink_mod.Session, "opened", opened)
    r.halt = halt  # type: ignore[assignment]  # (a recorder in the Event's place)
    r.run()
    assert stopped == [1] and machine.why == "motor power off"  # one try, its failure not written over the new session's reason


def test_an_adoption_that_fails_before_it_installs_the_session_is_tried_again(monkeypatch):
    machine = AbsentMachine("no USB device", "no_board", [])
    adopted, closed = [], []

    def adopt(session, spec, token):
        adopted.append(session)
        if len(adopted) == 1:
            raise RuntimeError("the swap failed before installing (test)")  # live.session stays the absent one
        live.session = session

    live = SimpleNamespace(session=SimpleNamespace(machine=machine), opening=None, retry_pending_release=lambda: None, adopt=adopt, swap=threading.Lock())
    clock = [0.0]
    monkeypatch.setattr(relink_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)
    monkeypatch.setattr(relink_mod.Session, "opened", lambda spec, opening: SimpleNamespace(close=lambda: closed.append(1)))
    r = Relink(live, SPEC)
    r.halt = Halt(9, clock)  # type: ignore[assignment]  # (a recorder in the Event's place)
    r.run()
    assert len(adopted) == 2 and closed == [1] and live.session is adopted[1]  # the failed one closed, the second adopted


def test_a_port_another_process_holds_is_looked_at_every_look_not_paced_as_a_full_open(monkeypatch):
    """12-07: the 1.0 server held the port, each open failed before any pipe existed, and the gap doubled to 256 s (`no_answer` was expensive)."""
    machine = AbsentMachine("starting", "no_board", [])
    waited, opens = _loop(monkeypatch, lambda: PortOpenError("cannot open the device: already open in another process", busy=True), machine, n=9)
    assert waited == [1.0] * 10 and len(opens) == 9  # (a try every look: nothing spent, nothing to space)
    assert machine.reason()[0] == "port_held" and machine.why.endswith("(next try in 1 s)")


def test_a_device_node_that_is_gone_is_a_look_too(monkeypatch):
    machine = AbsentMachine("starting", "no_board", [])
    waited, _ = _loop(monkeypatch, lambda: PortOpenError("cannot open the device: no such file", gone=True), machine, n=6)
    assert waited == [1.0] * 7 and machine.reason()[0] == "no_board"
