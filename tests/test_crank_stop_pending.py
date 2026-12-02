"""Round 7 review (f, d): a crank power Stop is pending until its state is applied, and a start admitted meanwhile is refused (it would run
before the stop otherwise); the pending flag clears on the fast path and on the thread that waits for a busy lock. And the power Stop's return
is bounded by the G474's answer plus the lock wait (STOP_WAIT_S), not by a zero that holds the lock."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast


from host.calrun import calwrites
from host.cranklevel import rigverbs
from host.contract import verbs
from host.served import realcmd, reallive
from host.session import powerverb
from tests.test_settle_failure import _engine


def test_a_start_admitted_while_a_crank_stop_is_pending_is_refused(monkeypatch):
    policy = verbs.policy_for("real")
    driving = sorted(t for t in policy.drives if t not in {v.type for v in verbs.rows() if v.stop_now})
    assert driving, "no driving verb type to probe with"
    msg = {"type": driving[0]}
    queued: list = []
    out: list = []
    live: Any = object.__new__(reallive.RealLive)
    live._stop_epoch, live._stops, live._admitted, live._stopped_here = 0, threading.Lock(), {}, set()
    live._wake, live.policy, live.stop_pending = threading.Event(), policy, True
    live.inbox = SimpleNamespace(put=lambda page, m: queued.append(m) or [], empty=lambda: True)
    live._out = out.append
    monkeypatch.setattr(realcmd, "admit", lambda live, m, page: True)
    assert live.command(msg, page=1) is False, "a start admitted while a crank Stop is pending was accepted"
    assert queued == [], "the refused start was queued anyway"
    assert out and "still being applied" in str(out[0].get("message", out[0].get("why", ""))), out


def test_the_pending_flag_clears_on_the_fast_path_and_on_the_waiting_thread(monkeypatch):
    calls: list = []
    eng = _engine(calls)
    eng.ramp_deg = None  # no trim: the settle is a no-op; the stop itself is the thing under test
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None: e.do_stop("operator (page)"))
    live = SimpleNamespace(crank=eng, _guarded=lambda fn, name: fn, stop_pending=False)
    powerverb.power(cast(Any, live), {"type": "power", "action": "stop"})
    assert live.stop_pending is False, "the fast path left the Stop pending"

    held, release = threading.Event(), threading.Event()

    def zero():
        with eng.lock:
            held.set()
            release.wait(5)

    holder = threading.Thread(target=zero, daemon=True)
    holder.start()
    assert held.wait(5)
    monkeypatch.setattr(powerverb, "STOP_WAIT_S", 0.05)
    powerverb.power(cast(Any, live), {"type": "power", "action": "stop"})
    assert live.stop_pending is True, "a Stop waiting for the lock is pending until it is applied"
    release.set()
    for t in threading.enumerate():
        if t.name == "crank-stop-state":
            t.join(5)
    assert live.stop_pending is False, "the waiting Stop's thread did not clear the pending flag"


def test_a_power_stop_is_sent_at_once_and_returns_after_the_reply_and_the_lock_wait(monkeypatch):
    """Nit (d): the bound is the G474's answer (up to REPLY_TIMEOUT) plus STOP_WAIT_S, not the zero that holds the lock: the stop is sent at
    once, and the verb returns well before the zero's 1.5 s hold ends."""
    calls: list = []
    eng = _engine(calls)
    eng.ramp_deg = None
    sent: list[float] = []

    class Slow:
        def power(self, action: str, *a):
            if action == "stop":
                sent.append(time.monotonic())
                time.sleep(0.3)  # the G474's answer, slow
            calls.append(action)

    eng.m = Slow()
    monkeypatch.setattr(calwrites, "_save_zero", lambda base, zero, reason, geom=None, origin=None: base)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    monkeypatch.setattr(rigverbs, "crank_power", lambda e, action, leg=None: e.do_stop("operator (page)"))
    held, release = threading.Event(), threading.Event()

    def zero():
        with eng.lock:
            held.set()
            release.wait(5)

    threading.Thread(target=zero, daemon=True).start()
    assert held.wait(5)
    live = SimpleNamespace(crank=eng, _guarded=lambda fn, name: fn, stop_pending=False)
    t0 = time.monotonic()
    powerverb.power(cast(Any, live), {"type": "power", "action": "stop"})
    elapsed = time.monotonic() - t0
    release.set()
    assert sent and sent[0] - t0 < 0.1, "the G474 was not told at once"
    assert elapsed < 0.3 + powerverb.STOP_WAIT_S + 0.3, f"the power Stop returned after {elapsed:.2f} s: not bounded by the reply and the wait"
