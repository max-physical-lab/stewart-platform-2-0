"""host/served/realtwin.py Twin, the machine's twin a hub owns for its lifetime (#398: every relink try built its own, ~17 s and a wall process,
and a REAL hub with the motor power off filled felix's memory overnight): built once however many sessions ask, shared by the sessions a demote and
a relink swap, closed with the hub, and kept apart from a session's own. Pure: twin_of is a stand-in with a counted close."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realtwin
from host.served.reallive import RealLive
from host.served.realsession import Session
from host.session import machsel
from tests.livestub import LeaseStub


class Safety:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


@pytest.fixture
def built(monkeypatch) -> list:
    made: list = []
    gate = threading.Event()
    gate.set()

    def twin_of(ball):
        gate.wait(5)
        made.append((ball, Safety()))
        return SimpleNamespace(ball=ball), made[-1][1]

    monkeypatch.setattr(realtwin, "twin_of", twin_of)
    made.append(gate)  # (made[0]: a gate a test clears to hold a build)
    return made


def builds(made: list) -> list:
    return made[1:]


def test_concurrent_asks_build_it_once(built):
    gate = built[0]
    gate.clear()
    t = realtwin.Twin("golf")
    got: list = []
    threads = [threading.Thread(target=lambda: got.append(t.get())) for _ in range(4)]
    for th in threads:
        th.start()
    gate.set()
    for th in threads:
        th.join(5)
    assert len(builds(built)) == 1 and len({id(g) for g in got}) == 1 and t.built is got[0]


def test_a_failed_build_is_not_kept(monkeypatch):
    calls = []

    def boom(ball):
        calls.append(ball)
        if len(calls) == 1:
            raise RuntimeError("the motion space is stale")
        return "plant", Safety()

    monkeypatch.setattr(realtwin, "twin_of", boom)
    t = realtwin.Twin("golf")
    with pytest.raises(RuntimeError):
        t.get()
    assert t.built is None and t.get()[0] == "plant" and len(calls) == 2


def test_another_ball_drops_the_built_twin_and_close_ends_it(built):
    t = realtwin.Twin("golf")
    _, first = t.get()
    t.use("golf")  # (the same ball: kept)
    assert first.closed == 0 and t.built is not None
    t.use("pingpong")
    assert first.closed == 1 and t.built is None and t.get()[0].ball == "pingpong"
    second = t.built[1]
    t.close()
    t.close()
    assert second.closed == 1 and t.built is None
    with pytest.raises(RuntimeError, match="closed"):
        t.get()


def test_a_session_with_its_own_twin_closes_it_and_one_with_the_hubs_leaves_it(built):
    own = Session.absent("none")
    own.ready()
    assert own.twin.built is not None
    safety = own.twin.built[1]
    own.close()
    assert safety.closed == 1
    hub = realtwin.Twin("golf")
    shared = Session.absent("none", twin=hub)
    shared.ready()
    shared.close()
    assert hub.built is not None and hub.built[1].closed == 0 and shared.twin.built is hub.built


def test_a_demote_hands_the_hubs_twin_to_the_new_absent_session_and_the_shutdown_closes_it(built, monkeypatch):
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, label="idle": None)
    hub = realtwin.Twin("golf")
    live = RealLive(
        cast(Any, Session.absent("first", twin=hub)),
        machsel.parse("real:sn:D6B0C1"),
        {},
        lambda m: None,
        LeaseStub(),
        1.0,
        twin=hub,
    )
    for n in range(3):  # a device that comes and goes: its sessions share one twin
        live.demote(f"unplugged {n}")
        assert live.session.twin is hub
    live.session.ready()
    assert len(builds(built)) == 1 and hub.built is not None and hub.built[1].closed == 0
    for c in list(live.companions):
        c.stop()
    safety = hub.built[1]
    live.end.close_twin()
    assert safety.closed == 1 and hub.built is None
