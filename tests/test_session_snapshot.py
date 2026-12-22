"""Concurrency guarantees for RealLive.snapshot() (N1) and the session mode label (N12, #843: the host mode's own label, read with no lock)."""

from __future__ import annotations

import threading
from collections import deque
from types import SimpleNamespace
from typing import Any, cast

from host.link import calmodel
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.served import realhold
from host.served.reallive import RealLive
from host.served.realsession import Session
from host.session import machsel
from host.session.host import Hold
from tests.livestub import session_stub


def _make_stub_session(label: str = "script", log_events: list | None = None):
    stub = session_stub()
    hold = Hold(label=label)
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

    def locked_with_swap(lv, why, stopped, session=None, label="idle", spec=None):
        # Simulate a concurrent adopt/demote swapping live._active while hold() holds old_s.runner.lock.
        with lv.swap:
            lv.session = cast(Any, new_s)
            lv.spec = spec_new
        swapped.set()
        return real_locked(lv, why, stopped, session=session, label=label, spec=spec)

    monkeypatch.setattr(realhold, "locked", locked_with_swap)
    live.hold(why="test-swap", stopped=True)

    assert swapped.is_set()
    # old_s was held, labeled idle, and logged; new_s was completely untouched without its lock. Neither was frozen:
    # a hold never writes the freeze (#1678: the daemon's, pinned through a Stop's run in test_stop_sends_trim_freeze).
    assert old_s.host.mode.label == "idle"
    assert old_s.host.trim_frozen is False, "a hold wrote the trim freeze, which is the daemon's to write"
    assert any(k == "watchdog_hold" for k, _ in old_events)
    assert new_s.host.mode.label == "move"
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
    """N12: Session.send_power('stop') never waits on runner.lock (a Stop's own hold, which every Stop takes, says idle: its label is that hold's)."""
    clock = Clock()
    log = EventLog(clock=clock)
    powered: list[tuple[str, int | None]] = []
    machine = SimpleNamespace(power=lambda action, leg=None: powered.append((action, leg)))
    s = Session(machine, calmodel.IDENTITY, clock, log)
    s.host.mode = Hold(label="script")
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
    assert s.mode == "script"  # (the Stop's trailing hold, not the machine's write, relabels it)
    log.close()


def test_a_release_leaves_the_session_idle_and_a_read_of_the_mode_takes_no_lock():
    """The drives are off after a release: no run is under way, so the host's mode says idle (the one label, on the mode)."""
    clock = Clock()
    log = EventLog(clock=clock)
    powered: list[tuple[str, int | None]] = []
    machine = SimpleNamespace(power=lambda action, leg=None: powered.append((action, leg)))
    s = Session(machine, calmodel.IDENTITY, clock, log)
    s.host.mode = Hold(label="move")  # (a finished move: still Move to the page)
    seen: list[str] = []
    with s.runner.lock:
        reader = threading.Thread(target=lambda: seen.append(s.mode))
        reader.start()
        reader.join(2.0)
    assert seen == ["move"]  # (read while another thread holds the runner's lock)
    s.send_power("release")
    assert powered == [("release", None)] and s.mode == "idle"
    log.close()


def test_hold_after_leaves_a_mode_started_after_locked_releases_runner_lock(monkeypatch):
    """N12 R1: if another mode starts between hold's locked() releasing runner.lock and after(), after() must not touch it: the host's mode, and so
    the session's label, are the new one's."""
    s = _make_stub_session("script")
    live = RealLive(cast(Any, s), machsel.parse("emu"), {}, lambda _m: None, None, 1.0)
    real_after = realhold.after

    def after_with_concurrent_start(lv, end, why, session=None):
        assert s.host.mode.label == "idle"  # locked() already relabelled it under runner.lock
        s.host.mode = SimpleNamespace(
            label="balance"
        )  # simulate a concurrent mode starting after runner.lock was released
        real_after(lv, end, why, session=session)

    monkeypatch.setattr(realhold, "after", after_with_concurrent_start)
    live.hold()
    assert s.host.mode.label == "balance"
