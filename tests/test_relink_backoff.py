"""The relink's pace (host/served/relink.py Pace, #398, 12-07): by what a try spent. A try that fails before any pipe exists (a port another process
holds, a node that is gone, no device) spent nothing: it is tried again every LOOK, however many times it fails (12-07: the 1.0 server held the
port and the gap doubled to 256 s). A try that spent a handshake waits as long as it spent. Only a failure the relink does not name (#403: it once
ended the thread) backs off, to BUG_CAP. A G474 whose drives give no read is no failure here: the session opens connected and waits
(tests/test_realpowerup.py). Pure: the open and the session are fakes."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from host.served import sessionopen
from hwc.motor.linkvocab import LinkError, PortOpenError
from host.machine.absent import CAUSES, AbsentMachine
from host.served import relink as relink_mod
from host.served.relink import BUG_CAP, LOOK, RESTART_TRIES, Pace, Relink, cause_of
from host.session import machsel
from space.runtime import SpaceError
from tests.livestub import live_stub

SPEC = machsel.MachineSpec("emu", None, None)


def test_a_try_that_spent_nothing_is_tried_again_every_look():
    p = Pace()
    assert [p.failed(0.0, True) for _ in range(50)] == [LOOK] * 50  # (no growth with the number of failures)


def test_a_try_that_spent_a_handshake_waits_as_long_as_it_spent():
    p = Pace()
    assert [p.failed(s, True) for s in (3.0, 0.2, 7.5, 0.0)] == [3.0, LOOK, 7.5, LOOK]


def test_an_unnamed_failure_backs_off_to_the_cap_and_a_named_one_resets_it():
    p = Pace()
    w = [p.failed(0.0, False) for _ in range(9)]
    assert w[:6] == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0] and w[-1] == BUG_CAP
    assert p.failed(0.0, True) == LOOK and p.failed(0.0, False) == LOOK


class Halt:
    """The relink's halt event: records each wait, moves the fake clock by it, and stops after `n` of them."""

    def __init__(self, n: int, clock: list[float], stopped: list | None = None):
        self.n, self.waited, self.clock, self.stopped = (
            n,
            [],
            clock,
            stopped,
        )  # stopped: set (non-empty) once stop() came

    def wait(self, w: float) -> bool:
        self.waited.append(w)
        self.clock[0] += w
        return len(self.waited) > self.n

    def is_set(self) -> bool:
        return bool(self.stopped)

    def set(self) -> None:
        pass


def _loop(monkeypatch, fails, machine, n: int = 9, spend: float = 0.0):
    """Relink.run against an open that spends `spend` s and raises `fails()` each try -> (the halt's waits, the opens' times)."""
    live = live_stub(
        session=SimpleNamespace(machine=machine), opening=None, twin=None, retry_pending_release=lambda: None
    )
    clock = [0.0]
    monkeypatch.setattr(relink_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)
    opens = []

    def opened(spec, opening, twin=None):
        opens.append(clock[0])
        clock[0] += spend
        raise fails()

    monkeypatch.setattr(sessionopen, "opened_session", opened)
    r = Relink(live, SPEC)
    halt = Halt(n, clock)
    r.halt = halt  # type: ignore[assignment]  # (a recorder in the Event's place: the waits are what is under test)
    r.run()
    return halt.waited, opens


def test_a_port_another_process_holds_is_looked_at_every_look(monkeypatch):
    """12-07: the 1.0 server held the port, each open failed before any pipe existed, and the gap doubled to 256 s."""
    machine = AbsentMachine("starting", "no_board")
    waited, opens = _loop(
        monkeypatch,
        lambda: PortOpenError("cannot open the device: already open in another process", busy=True),
        machine,
        n=9,
    )
    assert waited == [1.0] * 10 and len(opens) == 9  # (a try every look: nothing spent, nothing to space)
    assert machine.reason()[0] == "port_held" and machine.why.endswith("(next try in 1 s)")


def test_a_device_node_that_is_gone_is_a_look_too(monkeypatch):
    machine = AbsentMachine("starting", "no_board")
    waited, _ = _loop(
        monkeypatch, lambda: PortOpenError("cannot open the device: no such file", gone=True), machine, n=6
    )
    assert waited == [1.0] * 7 and machine.reason()[0] == "no_board"


def test_a_g474_that_sends_no_status_waits_as_long_as_its_handshake_took(monkeypatch):
    machine = AbsentMachine("starting", "no_board")
    waited, opens = _loop(
        monkeypatch, lambda: LinkError("the G474 sent nothing"), machine, n=RESTART_TRIES + 3, spend=3.0
    )
    assert waited[:2] == [1.0, 3.0] and set(waited[1:]) == {3.0} and machine.reason()[0] == "no_answer"
    assert [b - a for a, b in zip(opens, opens[1:], strict=False)] == [6.0] * (
        len(opens) - 1
    )  # (the handshake and an equal wait)


def test_a_restarting_emulator_says_so_for_its_first_tries(monkeypatch):
    machine = AbsentMachine("starting", "restarting")
    waited, _ = _loop(monkeypatch, lambda: LinkError("no answer yet"), machine, n=RESTART_TRIES)
    assert waited == [1.0] * (RESTART_TRIES + 1) and machine.reason()[0] == "restarting"
    _loop(monkeypatch, lambda: LinkError("no answer yet"), machine, n=RESTART_TRIES + 2)
    assert machine.reason()[0] == "no_answer"  # (then it says why it fails)


def test_an_unnamed_failure_does_not_end_the_relink(monkeypatch, caplog):
    machine = AbsentMachine("motor power off", "no_board")
    waited, opens = _loop(monkeypatch, lambda: SpaceError("the motion space is stale"), machine, n=5)
    assert len(opens) == 5 and waited == [1.0, 1.0, 2.0, 4.0, 8.0, 16.0]  # every try made, backing off
    assert machine.why.startswith("the motion space is stale") and "does not name" in caplog.text


def test_every_cause_the_relink_gives_is_one_the_pages_know():
    for e in (
        machsel.NoDevice("x"),
        machsel.MachineRefused("x"),
        LinkError("x"),
        PortOpenError("x", busy=True),
        PortOpenError("x", gone=True),
    ):
        assert cause_of(e) in CAUSES
    assert (
        "unread" not in CAUSES
    )  # (a G474 whose drives give no read is a connected session that waits, not an absent one)


def test_a_try_stopped_while_it_opened_leaves_the_hubs_session_alone(monkeypatch):
    machine = AbsentMachine("no device", "no_board")
    live = live_stub(
        session=SimpleNamespace(machine=machine), opening=None, twin=None, retry_pending_release=lambda: None
    )
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)
    r = Relink(live, SPEC)
    stopped: list[int] = []
    halt = Halt(9, [0.0], stopped)

    def opened(spec, opening, twin=None):
        stopped.append(1)  # stop() came during this open (the hub demoted: its session is another relink's now)
        raise LinkError("the G474 sent nothing")

    monkeypatch.setattr(sessionopen, "opened_session", opened)
    r.halt = halt  # type: ignore[assignment]  # (a recorder in the Event's place)
    r.run()
    assert (
        stopped == [1] and machine.why == "no device"
    )  # one try, its failure not written over the new session's reason


def test_an_adoption_that_fails_before_it_installs_the_session_is_tried_again(monkeypatch):
    machine = AbsentMachine("no USB device", "no_board")
    adopted, closed = [], []

    def adopt(session, spec, token):
        adopted.append(session)
        if len(adopted) == 1:
            raise RuntimeError("the swap failed before installing (test)")  # live.session stays the absent one
        live.session = session

    live = live_stub(
        session=SimpleNamespace(machine=machine),
        opening=None,
        twin=None,
        retry_pending_release=lambda: None,
        adopt=adopt,
        swap=threading.Lock(),
    )
    clock = [0.0]
    monkeypatch.setattr(relink_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)
    monkeypatch.setattr(
        sessionopen, "opened_session", lambda spec, opening, twin=None: SimpleNamespace(close=lambda: closed.append(1))
    )
    r = Relink(live, SPEC)
    r.halt = Halt(9, clock)  # type: ignore[assignment]  # (a recorder in the Event's place)
    r.run()
    assert (
        len(adopted) == 2 and closed == [1] and live.session is adopted[1]
    )  # the failed one closed, the second adopted


def test_a_look_that_raises_does_not_end_the_unplug_watch(monkeypatch):
    """A look (Unplug.check) that raised ended its thread without a word: the hub then kept a gone port's session for good. It is tried again,
    backing off, and the watch still ends at the look that takes the session down."""
    unplug = relink_mod.Unplug(SimpleNamespace(), period=0.5)
    looks = iter([False, OSError("ioreg"), OSError("ioreg"), False, True])

    def check() -> bool:
        x = next(looks)
        if isinstance(x, Exception):
            raise x
        return x

    monkeypatch.setattr(unplug, "check", check)
    halt = Halt(9, [0.0])
    monkeypatch.setattr(unplug, "halt", halt)
    unplug.watch()
    assert halt.waited == [0.5, 0.5, 1.0, 2.0, 0.5]
