"""The process's heap is frozen once, not per session (host/base/heap.py, #398). A freeze in RealRunner.start froze each session's cycles
(link, machine, keeper, runner, twin) for good, so every failed open of a REAL hub kept ~50 MB. The broken variants: a start that freezes
moves this test's heap out of the collector (the freeze count grows); a settle that freezes twice, or in a process that did not enable it,
moves a later session's objects there."""

from __future__ import annotations

import gc
from typing import Any, cast

import pytest

from host.base import heap
from tests.test_real_jump_guard import Machine, runner


@pytest.fixture
def fresh_heap(monkeypatch):
    gc.unfreeze()
    monkeypatch.setattr(heap, "PROCESS", heap.Heap())  # a process of its own for this test
    yield
    gc.unfreeze()


@pytest.mark.usefixtures("fresh_heap")
def test_a_runner_start_leaves_the_collector_alone():
    keep = [[i] for i in range(1000)]  # a session's objects: they must stay the collector's
    r = runner(cast(Any, Machine()))
    r.loop = lambda: None  # (the start's own work is under test, not the tick: the fake clock has no wall time)
    try:
        r.start()
        assert gc.get_freeze_count() == 0 and len(keep) == 1000
    finally:
        r.stop()


@pytest.mark.usefixtures("fresh_heap")
def test_settle_freezes_once_and_only_where_the_server_enabled_it():
    built = []
    assert heap.settle(lambda: built.append(1)) is False and built == [] and gc.get_freeze_count() == 0  # a library user: no-op
    heap.enable()
    long_lived = [[i] for i in range(50_000)]  # the heap the process keeps (modules, the collider's scene)
    assert heap.settle(lambda: built.append(1)) is True and built == [1]
    frozen = gc.get_freeze_count()
    assert frozen >= len(long_lived)
    session = [[i] for i in range(1000)]  # a later session's objects
    assert heap.settle(lambda: built.append(1)) is False and built == [1]  # once: the later session stays collectable
    # (not ==: a frozen object still dies by refcount, and threads left by earlier tests in the batch free a few, #478;
    # a second freeze would add the session's 1000 lists and more)
    assert gc.get_freeze_count() <= frozen and len(session) == 1000
