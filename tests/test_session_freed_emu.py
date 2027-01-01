"""A session the hub drops is freed (#398): a failed open (the ready wait refused: a REAL G474 with motor power off) and a closed session
leave nothing alive after a collection, with the server's heap policy on (host/base/heap.py: frozen once, at the hub's build). Before,
RtRunner.start froze each session's cycles, and every failed open of a REAL hub kept ~50 MB (felix ran out of memory, 12-06).
The emulator stands in for the G474 (one emulator process per open)."""

from __future__ import annotations

import gc
import weakref

import pytest

from host.served import sessionopen
from host.base import heap
from host.rules.opening import Opening
from host.served import realtwin, rtrun
from host.session import machsel
from host.session.ready import NotReady
from tests.emufix import SCALE, dark_start


@pytest.fixture
def server_heap(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    gc.unfreeze()
    monkeypatch.setattr(heap, "PROCESS", heap.Heap())  # a process of its own for this test
    heap.enable()  # the server's policy, for this test only (the process's heap restored after it)
    heap.settle(realtwin.shared)  # as the hub's build does, before its first session
    yield
    gc.unfreeze()


def _spied(monkeypatch) -> tuple[dict, list]:
    """(the weak references of what an open builds, the balls a twin was built for)."""
    refs: dict = {}
    built: list = []
    twin_of, start = realtwin.twin_of, rtrun.RtRunner.start

    def spy_twin(ball):
        plant, safety = twin_of(ball)
        refs["plant"] = weakref.ref(plant)
        built.append(ball)
        return plant, safety

    def spy_start(self):
        refs["runner"] = weakref.ref(self)
        start(self)

    monkeypatch.setattr(realtwin, "twin_of", spy_twin)
    monkeypatch.setattr(rtrun.RtRunner, "start", spy_start)
    return refs, built


def _alive(refs: dict) -> list[str]:
    gc.collect()
    return [k for k, r in refs.items() if r() is not None]


@pytest.mark.usefixtures("server_heap")
def test_failed_opens_leave_nothing_alive(monkeypatch):
    refs, _ = _spied(monkeypatch)

    def refuse(s, timeout):
        raise NotReady("the G474 is silent (test)", [0, 1, 2, 3, 4, 5], link="silent")

    monkeypatch.setattr(sessionopen, "await_ready", refuse)
    for _ in range(2):  # the first open settles the heap; the second is the hub's next relink try
        with pytest.raises(NotReady):
            sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE))
        assert heap.settled() and refs and _alive(refs) == []
        refs.clear()


@pytest.mark.usefixtures("server_heap")
def test_a_closed_session_leaves_nothing_alive(monkeypatch):
    refs, _ = _spied(monkeypatch)
    with dark_start():
        s = sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE))
    refs["session"] = weakref.ref(s)
    s.close()
    del s
    assert heap.settled() and _alive(refs) == []


@pytest.mark.usefixtures("server_heap")
def test_failed_opens_on_the_hubs_twin_build_it_once_and_leave_nothing_else_alive(monkeypatch):
    """The hub owns the twin (host/served/realtwin.py Twin): every relink try opens its session on it. The first try builds it; the others build
    nothing (the ~17 s and the wall's process were the cost of each try, #398), a failed session leaves nothing alive, and the session's close
    leaves the hub's twin standing."""
    refs, built = _spied(monkeypatch)
    ready, failing = sessionopen.await_ready, [True]

    def refuse(s, timeout):
        if failing[0]:
            raise NotReady("the G474 is silent (test)", [0, 1, 2, 3, 4, 5], link="silent")
        ready(s, timeout)

    monkeypatch.setattr(sessionopen, "await_ready", refuse)
    twin = realtwin.Twin("golf")
    for _ in range(3):
        with pytest.raises(NotReady):
            sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE), twin)
        assert (
            _alive({k: v for k, v in refs.items() if k != "plant"}) == []
        )  # (the twin's plant is the hub's: it stays)
    assert built == ["golf"] and twin.built is not None
    failing[0] = False
    with dark_start():
        s = sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE), twin)
    s.close()
    assert twin.built is not None  # (a session leaves a hub's twin to its owner)
    twin.close()
    assert twin.built is None
