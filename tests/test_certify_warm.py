"""The certify worker's first call paid its build (~8.9 s on felix: docs/process/449-run-latency.md, the cold−warm gap of every script
equals the zero-length plan_home's cold time). A served session's start starts the worker in the background, so the first Run or Go is
not the one that pays it: nothing waits on it, and a failure is printed, not raised (the first certification builds it again)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

from host.served import reallive
from tests.livestub import real_live
from host.safety import certify


class _Worker:
    instances: list = []

    def __init__(self, factory, signature, qos=None):
        self.signature = signature
        _Worker.instances.append(self)

    def close(self) -> None:
        pass


def _live(ready):
    """A served session's start, with only what RealLive.start touches: its threads (none to run), and a session whose twin is `ready`."""
    live: Any = real_live(None, lambda msg: None)
    live.thread = threading.Thread(target=lambda: None)
    live._others, live.companions = [], []
    live.session = SimpleNamespace(machine=SimpleNamespace(), ready=ready)
    return live


def _fresh(monkeypatch):
    _Worker.instances = []
    monkeypatch.setattr(certify, "Worker", _Worker)
    monkeypatch.setattr(certify, "_workers", {})


def test_the_session_start_does_not_wait_for_the_worker_to_be_started(monkeypatch):
    _fresh(monkeypatch)
    gate = threading.Event()

    def ready():  # the twin still building: the start must not wait for it
        gate.wait(10)
        return SimpleNamespace(signature="sig"), None
    live = _live(ready)
    t0 = time.monotonic()
    live.start()
    assert time.monotonic() - t0 < 2.0, "start returned while the twin was still building"
    assert _Worker.instances == []
    gate.set()
    for _ in range(500):
        if _Worker.instances:
            break
        time.sleep(0.01)
    assert len(_Worker.instances) == 1 and _Worker.instances[0].signature == "sig"


def test_the_first_certification_gets_the_warmed_worker(monkeypatch):
    _fresh(monkeypatch)
    live = _live(lambda: (SimpleNamespace(signature="sig"), None))
    live.start()
    for _ in range(500):
        if _Worker.instances:
            break
        time.sleep(0.01)
    assert len(_Worker.instances) == 1, "the worker was started by the start, before any certification asks for it"
    assert certify.worker("sig") is _Worker.instances[0], "the Run's worker is the warmed one: its build is not paid again"
    assert len(_Worker.instances) == 1


def test_a_failed_warm_up_is_printed_and_does_not_stop_the_session(monkeypatch, capsys):
    _fresh(monkeypatch)

    def ready():
        raise RuntimeError("no motion space")
    live = _live(ready)
    live.start()  # no exception
    for _ in range(500):
        if "warm-up" in capsys.readouterr().err:
            break
        time.sleep(0.01)
    else:
        raise AssertionError("the failed warm-up was not said")
    assert _Worker.instances == []


def test_an_absent_machine_warms_nothing(monkeypatch):
    _fresh(monkeypatch)
    live = _live(lambda: (SimpleNamespace(signature="sig"), None))
    monkeypatch.setattr(reallive.RealLive, "absent", property(lambda self: True))
    live.start()
    time.sleep(0.1)
    assert _Worker.instances == []
