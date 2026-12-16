"""Round 10 B4: a StopQueue whose thread cannot start (resource limit) must not wedge. The Stop runs inline on the caller's thread,
busy is cleared, and the admission's token is given back by the run (so drives are not refused for ever)."""

from __future__ import annotations

from typing import Any, cast


from host.served.realstops import StopQueue
from host.served.stopadmission import StopAdmission


def _failing_start(fn):
    raise RuntimeError("can't start new thread")


def test_a_stop_still_runs_when_its_thread_cannot_start():
    ran: list[dict] = []
    answered: list[tuple] = []
    q = StopQueue(run=lambda m: ran.append(m), answer=lambda p, m, why: answered.append((p, why)), start=_failing_start)
    q.submit("stop", 1, {"type": "power", "action": "stop"})
    assert len(ran) == 1, "the Stop never ran: its thread could not start and nothing ran it"
    assert answered == [], "a Stop that ran is not refused"
    assert q.busy is False and q.waiting == 0, "the queue is wedged busy with a call nobody runs"


def test_the_queue_serves_the_next_stop_after_a_failed_start():
    ran: list[dict] = []
    calls = {"n": 0}

    def start(fn):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("can't start new thread")
        fn()  # a thread that runs at once, here on the caller

    q = StopQueue(run=lambda m: ran.append(m), answer=lambda p, m, why: None, start=start)
    q.submit("stop", 1, {"n": 1})
    q.submit("stop", 2, {"n": 2})
    assert [m["n"] for m in ran] == [1, 2]


def test_a_failed_start_gives_the_admission_its_token_back():
    applied: list[dict] = []
    adm = StopAdmission(
        trim=cast(Any, _NoTrim()), run=lambda m: applied.append(m), answer=lambda p, m, why: None, start=_failing_start
    )
    adm.take_token()  # the Stop's token, taken with its epoch bump at admission (StopAdmission.admit)
    adm.submit_stop("stop", 1, {"type": "power", "action": "stop"})
    assert len(applied) == 1, "the Stop's state was not applied"
    assert adm.tokens == 0, "the Stop's token leaked: every later drive would be refused"


class _NoTrim:
    def close_and_freeze(self) -> None: ...

    def thaw(self) -> None: ...

    def frozen(self) -> bool:
        return False
