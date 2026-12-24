"""Probe, not for main: two recordings saved at once by two threads (a Stop's hold and a start's handover), and a shutdown that reads the list
of saves between a save's entry and its thread's start."""

import threading
from types import SimpleNamespace

from host.served import runfiles
from tests.livestub import live_stub


def _rec(name):
    return SimpleNamespace(
        name=name, label=name, trim=None, meta={}, events_dropped=0, writable=lambda: True, settle_imu=lambda: None,
        kept=lambda: (SimpleNamespace(wire=lambda: b""), [], []),
    )


def _between(monkeypatch, then):
    """`then()` once, at the first save's `start()`, before it starts."""
    real, once = threading.Thread, []

    class T(real):
        def start(self):
            if self.name == "run export" and not once:
                once.append(1)
                then()
            super().start()

    monkeypatch.setattr(runfiles.threading, "Thread", T)


def test_two_saves_at_once_are_both_waited_for(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    done = threading.Event()
    monkeypatch.setattr(runfiles, "_save", lambda live, name, *a: done.wait(5))
    live = live_stub(_out=lambda m: None)

    def other():
        t = threading.Thread(target=lambda: runfiles.save_soon(live, _rec("two"), "stopped"))
        t.start()
        t.join(1.0)

    _between(monkeypatch, other)
    runfiles.save_soon(live, _rec("one"), "stopped")
    n = len(live.recs.savers)
    done.set()
    print("\n== two saves at once: the shutdown waits for", n)
    assert n == 2


def test_a_shutdown_between_a_saves_entry_and_its_start(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(runfiles, "_save", lambda *a: None)
    live, said = live_stub(_out=lambda m: None), []

    def join():
        try:
            runfiles.join_saves(live)
        except RuntimeError as e:
            said.append(str(e))

    _between(monkeypatch, join)
    runfiles.save_soon(live, _rec("one"), "stopped")
    print("\n== join_saves before the start:", said)
    assert not said
