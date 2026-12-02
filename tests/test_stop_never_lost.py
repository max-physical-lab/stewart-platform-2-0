"""Round 10 B6: a Stop is never lost. Whatever raises after the Stop is admitted (its freeze and Follow close, the inbox, the queue's
thread, the machine's stop), the Stop still reaches the machine (its run), its token is given back, and the page is told (an error or
refusal frame). A Stop that disappears would leave a moving machine with the drives refused for ever (a pending token)."""

from __future__ import annotations

import threading
import time

import pytest
from types import SimpleNamespace
from typing import Any


from host.served import realcmd, reallive
from host.served.realstops import StopQueue
from tests.livestub import double_live

STOP = {"type": "power", "action": "stop"}


def _served(monkeypatch, emit=None, body=None, stop=None):
    """A live whose Stop's run is recorded in `sent` (its G474 stop), unless `body` replaces `_run`; `emit` is the emitter (default: frames)."""
    monkeypatch.setattr(realcmd, "admit", lambda live, msg, page: True)
    monkeypatch.setattr(reallive.verbs, "stop_now_keys", lambda: frozenset({"stop-key"}))
    frames: list[dict] = []
    sent: list[dict] = []

    def run(self, page, msg, epoch=None):  # the Stop's run: its G474 stop (realcmd.run)
        sent.append(msg)
        return None

    live: Any = double_live(emit or frames.append, body={"_run": run, **(body or {})}, stop=stop)
    live.policy = SimpleNamespace(key=lambda m: "stop-key" if m.get("action") == "stop" else "drive-key", drives=frozenset())
    live.inbox = SimpleNamespace(put=lambda page, msg: [], empty=lambda: True)
    live.session = SimpleNamespace(host=SimpleNamespace(trim_frozen=False), machine=None)
    live.vision = SimpleNamespace(set_follow=lambda on, *a: None)
    return live, frames, sent


def _told(frames: list[dict]) -> bool:
    return any(f.get("type") in ("error", "refused") for f in frames)


def _settle(live) -> None:
    """The Stop's run is on the queue's thread: wait until the queue is idle (its run has returned or been answered)."""
    end = time.monotonic() + 3.0
    while live.stops.queue.busy and time.monotonic() < end:
        time.sleep(0.005)


def _assert_never_lost(live, frames, sent, told: bool = True):
    assert sent == [STOP], "the Stop never reached the machine (its G474 stop was not sent)"
    assert live.stops.tokens == 0, "the Stop's token leaked: drives are refused for ever"
    assert _told(frames) is told, "the page was told (or not) about its Stop's failure"


def test_a_stop_whose_freeze_raises_still_stops_and_is_reported(monkeypatch):
    live, frames, sent = _served(monkeypatch)

    def boom(on, *a):
        raise OSError("vision closed")

    live.vision = SimpleNamespace(set_follow=boom)
    assert live.command(STOP, page=1) is True
    _settle(live)
    _assert_never_lost(live, frames, sent)
    assert live.stops.epoch == 1, "the admission did not bump the Stop count"


def test_a_stop_whose_inbox_put_raises_still_stops_and_is_reported(monkeypatch):
    live, frames, sent = _served(monkeypatch)

    def boom(page, msg):
        raise RuntimeError("inbox broke")

    live.inbox = SimpleNamespace(put=boom, empty=lambda: True)
    assert live.command(STOP, page=1) is True
    _settle(live)
    _assert_never_lost(live, frames, sent)


def test_a_stop_whose_thread_cannot_start_still_stops(monkeypatch):
    live, frames, sent = _served(monkeypatch)

    def no_thread(fn):
        raise RuntimeError("can't start new thread")

    live.stops.queue = StopQueue(run=lambda msg: (sent.append(msg), None)[1], answer=lambda p, m, why: frames.append({"type": "refused", "to": p, "message": why}), start=no_thread)
    assert live.command(STOP, page=1) is True
    _settle(live)
    _assert_never_lost(live, frames, sent, told=False)  # the Stop ran inline: nothing failed for its page


def test_a_stop_whose_machine_stop_raises_tells_its_page_and_gives_its_token_back(monkeypatch):
    sent: list[dict] = []

    def machine_boom(self, page, msg, epoch=None):
        sent.append(msg)
        raise RuntimeError("no pipe")

    live, frames, _ = _served(monkeypatch, body={"_run": machine_boom})
    assert live.command(STOP, page=1) is True
    _settle(live)
    assert sent == [STOP], "the Stop's machine stop was not attempted"
    assert live.stops.tokens == 0, "the token leaked"
    assert any(f.get("to") == 1 or f.get("type") == "refused" for f in frames), "the page was not told"


def test_a_stop_whose_dropped_refusal_emit_raises_still_stops_and_its_token_returns(monkeypatch):
    """Round 11 #137: the Stop answers the drives it drops (their refusals) before it is submitted. An emit that raises there (the page's socket
    gone) must not skip the Stop's submit: the Stop reaches the machine, its token is given back, and a later drive is not refused."""

    def broken_emit(msg):
        raise OSError("hub socket gone")  # the emit of the dropped drive's refusal

    live, frames, sent = _served(monkeypatch, emit=broken_emit)
    drive = {"type": "power", "action": "enable"}
    live.policy = SimpleNamespace(key=lambda m: "stop-key" if m.get("action") == "stop" else "drive-key", drives=frozenset({"power"}))
    live.inbox = SimpleNamespace(put=lambda page, msg: [(2, drive, "dropped: a Stop came after it")], empty=lambda: True)
    assert live.command(STOP, page=1) is True, "the Stop's command raised instead of going on"
    _settle(live)
    _assert_never_lost(live, frames, sent, told=False)
    assert live.stops.admit("later", "drive-key", False, drive, frozenset({"power"})) is None, "a later drive is refused: a token leaked"


def test_a_watchdog_hold_that_raises_twice_ends_the_session_with_the_drives_told_stop(monkeypatch):
    """Round 10 INJ4 (proof, no change needed): the watchdog's hold raises, its failure path's hold raises too. The exception leaves the watchdog
    thread, and the thread guard ends the session (`_die`): the shutdown tells the drives stop, the pages are told fatally, and no Stop token is
    left pending. Nothing a Stop admitted is lost, and no drive is left running unheld."""
    closed: list[str] = []

    class OneTick:  # the watchdog's loop: one pass, then its stop
        def __init__(self):
            self.n = 0

        def wait(self, t):
            self.n += 1
            return self.n > 1

        def set(self):
            pass

    def shutdown(self):
        closed.append("shutdown: drives told stop")

    live, frames, _sent = _served(monkeypatch, body={"_shutdown": shutdown}, stop=OneTick())
    live.session = SimpleNamespace(host=SimpleNamespace(mode=object(), trim_frozen=False), machine=None, runner=SimpleNamespace(lock=threading.RLock()), log=SimpleNamespace(add=lambda *a, **k: None))
    live.started_by, live.lease = 1, SimpleNamespace(holder=2)  # a page no longer leads a non-Hold mode: the watchdog holds it

    def boom(*a, **k):
        raise RuntimeError("hold broke")

    live.hold = boom
    with pytest.raises(RuntimeError, match="hold broke"):
        live.watchdog_body()  # (the guard re-raises after it ends the session, as the thread would)
    end = time.monotonic() + 2.0
    while not closed and time.monotonic() < end:
        time.sleep(0.005)
    assert live.fatal and closed == ["shutdown: drives told stop"], "the session did not end with the drives told stop"
    assert live.stops.tokens == 0
    assert any(f.get("type") == "fatal" for f in frames), "the pages were not told fatally"


def test_a_stop_fallback_whose_refusal_emit_raises_still_stops_and_frees_its_token(monkeypatch):
    """Round 12 #149: the fallback (a Stop whose admission raised) submits the Stop before it answers the page; a raising answer cannot
    strand the admitted token (the same class as #137)."""

    def broken_emit(msg):
        raise OSError("hub socket gone")

    live, _frames, sent = _served(monkeypatch, emit=broken_emit)

    def boom(on, *a):
        raise OSError("vision closed")

    live.vision = SimpleNamespace(set_follow=boom)  # the admission raises: the fallback answers and submits
    assert live.command(STOP, page=1) is True, "the fallback's raising answer escaped the command"
    _settle(live)
    assert sent == [STOP], "the Stop never reached the machine"
    assert live.stops.tokens == 0, "the admitted token is pending for ever"


def test_a_stop_fallback_submits_the_stop_before_it_answers_the_page(monkeypatch):
    """Round 12 #149, pinned by order: the fallback's Stop submit is called before the page's refusal is emitted, so an answer that raises
    (or blocks) can never be ahead of the Stop that must go on."""
    live, _frames, sent = _served(monkeypatch)
    order: list[str] = []

    def boom(on, *a):
        raise OSError("vision closed")

    live.vision = SimpleNamespace(set_follow=boom)  # the admission raises: the fallback answers and submits
    real_submit = live.stops.submit_stop

    def submit(kind, page, msg):
        order.append("submit")
        real_submit(kind, page, msg)

    live.stops.submit_stop = submit
    live._out = lambda msg: order.append("answer")
    assert live.command(STOP, page=1) is True
    _settle(live)
    assert order == ["submit", "answer"], f"the page was answered before the Stop was submitted: {order}"
    assert sent == [STOP]
