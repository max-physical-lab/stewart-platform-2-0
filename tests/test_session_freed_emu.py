"""A session the hub drops is freed (#398): a failed open (the ready wait refused: a REAL G474 with motor power off) and a closed session
leave nothing alive after a collection, with the server's heap policy on (host/base/heap.py: frozen once, at the hub's build). Before,
RealRunner.start froze each session's cycles, and every failed open of a REAL hub kept ~50 MB (felix ran out of memory, 12-06).
The emulator stands in for the G474 (one emulator process per open)."""

from __future__ import annotations

import gc
import weakref

import pytest

from host.base import heap
from host.rules.opening import Opening
from host.served import realrun, realsession, realtwin
from host.session import machsel
from host.session.ready import NotReady


@pytest.fixture
def server_heap(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    gc.unfreeze()
    monkeypatch.setattr(heap, "PROCESS", heap.Heap())  # a process of its own for this test
    heap.enable()  # the server's policy, for this test only (the process's heap restored after it)
    heap.settle(realtwin.shared)  # as the hub's build does, before its first session
    yield
    gc.unfreeze()


def _spied(monkeypatch) -> dict:
    refs: dict = {}
    twin_of, start = realsession.twin_of, realrun.RealRunner.start

    def spy_twin(ball):
        plant, safety = twin_of(ball)
        refs["plant"] = weakref.ref(plant)
        return plant, safety

    def spy_start(self):
        refs["runner"] = weakref.ref(self)
        start(self)

    monkeypatch.setattr(realsession, "twin_of", spy_twin)
    monkeypatch.setattr(realrun.RealRunner, "start", spy_start)
    return refs


def _alive(refs: dict) -> list[str]:
    gc.collect()
    return [k for k, r in refs.items() if r() is not None]


@pytest.mark.usefixtures("server_heap")
def test_failed_opens_leave_nothing_alive(monkeypatch):
    refs = _spied(monkeypatch)

    def refuse(s, timeout):
        raise NotReady("legs [0..5] give no read (test)", [0, 1, 2, 3, 4, 5])

    monkeypatch.setattr(realsession, "await_ready", refuse)
    for _ in range(2):  # the first open settles the heap; the second is the hub's next relink try
        with pytest.raises(NotReady):
            realsession.Session.opened(machsel.parse("emu"), Opening(scale=0.25))
        assert heap.settled() and refs and _alive(refs) == []
        refs.clear()


@pytest.mark.usefixtures("server_heap")
def test_a_closed_session_leaves_nothing_alive(monkeypatch):
    refs = _spied(monkeypatch)
    s = realsession.Session.opened(machsel.parse("emu"), Opening(scale=0.25))
    refs["session"] = weakref.ref(s)
    s.close()
    del s
    assert heap.settled() and _alive(refs) == []
