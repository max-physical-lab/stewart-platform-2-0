"""The zero's commit point runs under the one admission helper (StopAdmission.commit, passed to rezero as `guard`): a zero admitted
before a Stop does not commit, and a Stop admitted during the commit waits for it (so the commit happens before the Stop, never after it)."""

import threading
from types import SimpleNamespace

import pytest

from host.calrun import calwrites, rezero
from tests.livestub import live_stub, session_stub, stops_for

STOP = {"type": "power", "action": "stop"}


def _live():
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state="off"))
    live = live_stub(
        session=session_stub(host=SimpleNamespace(trim_frozen=False), machine=machine, calib=SimpleNamespace(rev=1)),
        vision=None,
    )
    live.stops = stops_for(live)
    return live


def _fake_rezero(monkeypatch, commit_log: list, *, during=None):
    """rezero with its commit made in place (no guard: the caller's Stop check is the commit's); `during` runs inside the commit."""

    def fake(session, truth, legs, **kw):
        def commit():
            rezero.admitted(
                kw.get("stops"), kw.get("epoch")
            )  # (the admission rezero makes before its first move and before its publish)
            if during is not None:
                during()  # (a Stop admitted during the commit comes after the check: it waits for the lock the commit holds)
            commit_log.append("commit")
            return {"legs": list(legs), "turns": {}, "zero": {}, "read": [], "rev": 2}

        return commit()

    monkeypatch.setattr(rezero, "rezero", fake)


def test_a_zero_admitted_before_a_stop_does_not_commit(monkeypatch):
    commits: list = []
    _fake_rezero(monkeypatch, commits)
    live = _live()
    epoch = live.stops.admitted_epoch(None)  # the zero's admission
    assert live.stops.admit("stop", "stop", True, STOP, frozenset()) is None
    live.stops.give_token()
    with pytest.raises(ValueError, match="Stop came"):
        calwrites.zero_from_truth(
            live.session, [0], [0.0] * 6, 1, 10.0, stops=live.stops, epoch=epoch, camera=True, keep_fraction=False
        )
    assert commits == [], "a zero a Stop voided was committed"


def test_a_stop_admitted_during_the_commit_is_admitted_at_once_and_the_commit_completes(monkeypatch):
    """Round 17 #203, round 18: a Stop admitted during the zero's commit is admitted at once, and the commit completes (no second check, no
    rollback): the zero is linearized before the Stop's hold, which waits for the engine's lock the zero holds."""
    order: list = []
    live = _live()
    epoch = live.stops.admitted_epoch(None)
    admitted: list = []

    def stop_during_commit():
        t = threading.Thread(
            target=lambda: (live.stops.admit("stop", "stop", True, STOP, frozenset()), admitted.append(True))
        )
        t.start()
        t.join(0.5)
        order.append("commit ends")

    _fake_rezero(monkeypatch, order, during=stop_during_commit)
    calwrites.zero_from_truth(
        live.session, [0], [0.0] * 6, 1, 10.0, stops=live.stops, epoch=epoch, camera=True, keep_fraction=False
    )
    assert admitted == [True], "the Stop waited for the commit: the admission lock was held over it"
    assert order == ["commit", "commit ends"] or order == ["commit ends", "commit"], (
        f"the commit did not complete: {order}"
    )
    assert "rollback" not in order


def test_a_zero_without_an_admission_commits_unguarded(monkeypatch):
    """No Stop count (a caller without an admission): the zero runs with no check, as the lock-holding caller makes it."""
    seen: list = []

    def fake(session, truth, legs, **kw):
        seen.append(True)
        return {"legs": list(legs), "turns": {}, "zero": {}, "read": [], "rev": 2}

    monkeypatch.setattr(rezero, "rezero", fake)
    calwrites.zero_from_truth(
        SimpleNamespace(
            machine=SimpleNamespace(status=lambda: SimpleNamespace(state="off")), calib=SimpleNamespace(rev=1)
        ),
        [0],
        [0.0] * 6,
        1,
        10.0,
        camera=True,
        keep_fraction=False,
    )
    assert seen == [True]
