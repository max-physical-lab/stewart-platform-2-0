"""The relink's wait between tries (host/served/relink.py, #398): exponential per kind of failure, capped by what a try costs. A cheap try (no
board, a held port) doubles up to BACKOFF[1]; an expensive one (the G474 answers but its drives give no read: motor power off) doubles up to
SLOW_CAP; a change of kind starts over. The reason the pages see says when the next try is. Pure: the open and the session are fakes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host.machine.absent import AbsentMachine
from host.served import relink as relink_mod
from host.served.relink import BACKOFF, SLOW_CAP, Relink, next_wait
from host.session import machsel
from host.session.ready import NotReady

SPEC = machsel.MachineSpec("emu", None, None)


def waits(causes: list[str]) -> list[float]:
    wait, last, out = BACKOFF[0], None, []
    for c in causes:
        wait, last = next_wait(wait, c, last), c
        out.append(wait)
    return out


def test_a_cheap_failure_doubles_up_to_the_short_cap():
    assert waits(["no_board"] * 6) == [1.0, 2.0, 4.0, 5.0, 5.0, 5.0]


def test_an_expensive_failure_doubles_up_to_the_long_cap():
    w = waits(["unread"] * 12)
    assert w[:6] == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0]
    assert w[-1] == SLOW_CAP and all(b >= a for a, b in zip(w, w[1:], strict=False))


def test_no_answer_is_expensive_and_unread_continues_its_doubling():
    assert waits(["no_answer", "unread", "no_answer", "unread"]) == [1.0, 2.0, 4.0, 8.0]


def test_a_change_of_kind_starts_over():
    w = waits(["no_board"] * 5 + ["unread"] * 4 + ["no_board"])
    assert w[5:] == [1.0, 2.0, 4.0, 8.0, 1.0]  # a board that appears is tried at once; one that leaves is looked for at the short pace again


class Halt:
    """The relink's halt event: records each wait, and stops after `n` of them."""

    def __init__(self, n: int):
        self.n, self.waited = n, []

    def wait(self, w: float) -> bool:
        self.waited.append(w)
        return len(self.waited) > self.n

    def is_set(self) -> bool:
        return False

    def set(self) -> None:
        pass


def test_the_loop_waits_longer_after_each_expensive_failure_and_says_when_it_tries_again(monkeypatch):
    machine = AbsentMachine("motor power off", "unread", [0, 1, 2, 3, 4, 5])
    live = SimpleNamespace(session=SimpleNamespace(machine=machine), opening=None, retry_pending_release=lambda: None)
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)

    def opened(spec, opening):
        raise NotReady("legs [0..5] give no read", [0, 1, 2, 3, 4, 5])

    monkeypatch.setattr(relink_mod.Session, "opened", opened)
    r = Relink(live, SPEC)
    halt = Halt(9)
    r._halt = halt  # type: ignore[assignment]  # (a recorder in the Event's place: the waits are what is under test)
    r._run()
    assert halt.waited == [1.0, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0, 256.0]  # (the first: before the first try)
    assert machine.reason()[0] == "unread" and machine.why.endswith("(next try in 256 s)")


@pytest.mark.parametrize("cause", sorted(relink_mod.EXPENSIVE))
def test_the_expensive_causes_are_causes_the_pages_know(cause):
    from host.machine.absent import CAUSES

    assert cause in CAUSES
