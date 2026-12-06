"""Concurrency guarantees for RealLive.snapshot() (N1) and RealSession.mode locking (N12)."""

from __future__ import annotations

import threading
from collections import deque
from types import SimpleNamespace
from typing import Any, cast

from host.link import calmodel
from host.link.linkio import Clock, EventLog
from host.served import realhold
from host.served.reallive import RealLive
from host.served.realsession import Session
from host.session import machsel
from host.session.host import Hold
from tests.livestub import session_stub


def _make_stub_session(label: str = "script", log_events: list | None = None):
    stub = session_stub()
    stub.mode = label
    hold = Hold()
    stub.host = SimpleNamespace(mode=hold, t=1.0, trim=None, trim_frozen=False, setpoint=hold.target, ticks=deque())
    stub.runner = SimpleNamespace(lock=threading.RLock())
    if log_events is not None:
        stub.log = SimpleNamespace(add=lambda kind, **kw: log_events.append((kind, kw)))
    return stub


def test_hold_operates_exclusively_on_snapped_session_even_if_swapped_mid_hold(monkeypatch):
    """N1: if live.session swaps after hold() acquires old.runner.lock, locked() and after() still act only on old."""
    old_events: list = []
    new_events: list = []
    old_s = _make_stub_session("script", old_events)
    new_s = _make_stub_session("move", new_events)

    spec_old = machsel.parse("emu")
    spec_new = machsel.parse("real:sn:TEST1")
    live = RealLive(cast(Any, old_s), spec_old, {}, lambda _m: None, None, 1.0)

    real_locked = realhold.locked
    swapped = threading.Event()

    def locked_with_swap(lv, why, stopped, session=None, keep_label=False, spec=None):
        # Simulate a concurrent adopt/demote swapping live._active while hold() holds old_s.runner.lock.
        with lv.swap:
            lv.session = cast(Any, new_s)
            lv.spec = spec_new
        swapped.set()
        return real_locked(lv, why, stopped, session=session, keep_label=keep_label, spec=spec)

    monkeypatch.setattr(realhold, "locked", locked_with_swap)
    live.hold(why="test-swap", keep_label=False, stopped=True)

    assert swapped.is_set()
    # old_s was held, frozen, labeled idle, and logged; new_s was completely untouched without its lock.
    assert old_s.mode == "idle"
    assert old_s.host.trim_frozen is True
    assert any(k == "watchdog_hold" for k, _ in old_events)
    assert new_s.mode == "move"
    assert new_s.host.trim_frozen is False
    assert new_events == []


def test_snapshot_always_returns_matching_session_and_spec_across_concurrent_swaps():
    """N1: snapshot() returns an atomic (session, spec) tuple, never tearing old session with new spec."""
    s_a = Session.absent("a")
    s_b = Session.absent("b")
    spec_a = machsel.MachineSpec("real", "/dev/cu.a", "SER_A")
    spec_b = machsel.MachineSpec("real", "/dev/cu.b", "SER_B")
    live = RealLive(cast(Any, s_a), spec_a, {}, lambda _m: None, None, 1.0)
    errors: list[BaseException] = []
    done = threading.Event()

    def swapper() -> None:
        try:
            for k in range(200):
                s, sp = (s_b, spec_b) if k % 2 == 0 else (s_a, spec_a)
                with live.swap:
                    live.adopt(s, sp)
        except BaseException as e:
            errors.append(e)
        finally:
            done.set()

    def reader() -> None:
        try:
            while not done.is_set():
                s, sp = live.snapshot()
                assert (s is s_a and sp is spec_a) or (s is s_b and sp is spec_b), (s, sp)
        except BaseException as e:
            errors.append(e)

    rt = threading.Thread(target=reader)
    wt = threading.Thread(target=swapper)
    rt.start()
    wt.start()
    wt.join(10.0)
    rt.join(10.0)
    assert not wt.is_alive() and not rt.is_alive()
    assert not errors


def test_session_mode_stop_never_blocks_on_runner_lock():
    """N12: Session.send_power('stop') updates Session.mode via its leaf lock even while runner.lock is held."""
    clock = Clock()
    log = EventLog(clock=clock)
    powered: list[tuple[str, int | None]] = []
    machine = SimpleNamespace(power=lambda action, leg=None: powered.append((action, leg)))
    s = Session(machine, calmodel.IDENTITY, clock, log)
    s.mode = "script"
    finished = threading.Event()
    errors: list[BaseException] = []

    def stop_caller() -> None:
        try:
            s.send_power("stop")
        except BaseException as e:
            errors.append(e)
        finally:
            finished.set()

    with s.runner.lock:
        t = threading.Thread(target=stop_caller)
        t.start()
        assert finished.wait(2.0), "send_power('stop') must never block on runner.lock"
        t.join(2.0)

    assert not errors
    assert powered == [("stop", None)]
    assert s.mode == "idle"
    log.close()


def test_hold_after_does_not_clobber_mode_started_after_locked_releases_runner_lock(monkeypatch):
    """N12 R1: if another mode starts between hold's locked() releasing runner.lock and after(), after() must not reset s.mode to 'idle'."""
    s = _make_stub_session("script")
    live = RealLive(cast(Any, s), machsel.parse("emu"), {}, lambda _m: None, None, 1.0)
    real_after = realhold.after

    def after_with_concurrent_start(lv, end, why, keep_label, session=None):
        assert s.mode == "idle"  # locked() already cleared it under runner.lock
        s.mode = "balance"  # simulate a concurrent mode starting after runner.lock was released
        real_after(lv, end, why, keep_label, session=session)

    monkeypatch.setattr(realhold, "after", after_with_concurrent_start)
    live.hold(keep_label=False)
    assert s.mode == "balance"
