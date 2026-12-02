"""The zero's commit point runs under the one admission helper (StopAdmission.admission_guard, passed to rezero as `guard`): a zero admitted
before a Stop does not commit, and a Stop admitted during the commit waits for it (so the commit happens before the Stop, never after it)."""

import threading
from types import SimpleNamespace

import pytest

from host.calrun import calwrites, rezero
from tests.livestub import session_stub, stops_for

STOP = {"type": "power", "action": "stop"}


def _live():
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state="off"))
    live = SimpleNamespace(session=session_stub(host=SimpleNamespace(trim_frozen=False), machine=machine, calib=SimpleNamespace(rev=1)), vision=None)
    live.stops = stops_for(live)
    return live


def _fake_rezero(monkeypatch, commit_log: list, *, during=None):
    """rezero with its commit made through `guard` (as rezero does); `during` runs inside the commit, under the guard."""

    def fake(session, truth, legs, guard=None, **kw):
        def commit():
            if during is not None:
                during()
            commit_log.append("commit")
            return {"legs": list(legs), "turns": {}, "zero": {}, "read": [], "rev": 2}

        return guard(commit) if guard is not None else commit()

    monkeypatch.setattr(rezero, "rezero", fake)


def test_a_zero_admitted_before_a_stop_does_not_commit(monkeypatch):
    commits: list = []
    _fake_rezero(monkeypatch, commits)
    live = _live()
    epoch = live.stops.admitted_epoch(None)  # the zero's admission
    assert live.stops.admit("stop", "stop", True, STOP, frozenset()) is None
    live.stops.give_token()
    with pytest.raises(ValueError, match="Stop came"):
        calwrites.zero_from_truth(live.session, [0], [0.0] * 6, 1, False, "manual", 10.0, stops=live.stops, epoch=epoch)
    assert commits == [], "a zero a Stop voided was committed"


def test_a_stop_admitted_during_the_commit_waits_for_it(monkeypatch):
    """The commit is ordered before the Stop's admission: the Stop's thread blocks on the admission lock until the commit returns."""
    order: list = []
    live = _live()
    epoch = live.stops.admitted_epoch(None)
    threads: list = []

    def stop_during_commit():
        t = threading.Thread(target=lambda: (live.stops.admit("stop", "stop", True, STOP, frozenset()), order.append("stop admitted")))
        threads.append(t)
        t.start()
        t.join(0.2)  # the Stop is waiting on the admission lock the commit holds
        order.append("commit ends")

    _fake_rezero(monkeypatch, order, during=stop_during_commit)
    calwrites.zero_from_truth(live.session, [0], [0.0] * 6, 1, False, "manual", 10.0, stops=live.stops, epoch=epoch)
    threads[0].join(5)
    assert order.index("commit ends") < order.index("stop admitted"), f"the Stop was admitted during the commit: {order}"


def test_a_zero_without_an_admission_commits_unguarded(monkeypatch):
    seen: list = []

    def fake(session, truth, legs, guard=None, **kw):
        seen.append(guard)
        return {"legs": list(legs), "turns": {}, "zero": {}, "read": [], "rev": 2}

    monkeypatch.setattr(rezero, "rezero", fake)
    calwrites.zero_from_truth(SimpleNamespace(machine=SimpleNamespace(status=lambda: SimpleNamespace(state="off")), calib=SimpleNamespace(rev=1)), [0], [0.0] * 6, 1, False, "manual", 10.0)
    assert seen == [None]
