"""cal.status says when the store has moved past the rev the live session applied (#924).

The hub reads the store when a session opens and never again, so a write leaves the session behind until a new one opens (APPLY_NEXT). These
tests drive the real `cal.status` handler on an emulator session opened on a flat store file: stale after a write, applied after a new session."""

import json
from types import SimpleNamespace

from host.calrun import calhandlers
from host.calrun.calreads import applied_view
from host.cal.calstore import CalStore
from host.rules.applied import APPLY_NEXT
from host.served.realsession import Session
from host.session import machsel
from tests.emufix import powered

# a flat store the emulator takes as its machine (the fields a bring-up leaves on the real hub's file)
STORE = {
    "version": 1,
    "legmap": [1, 2, 3, 4, 5, 6],
    "sign": [1] * 6,
    "turns": [0, -1, -1, -1, 0, -1],
    "zero": [0.01, -0.02, 0.0, 0.0, 0.0, 0.0],
    "current_ma": [3000] * 6,
    "meta": {"measured": False, "note": "test store"},
}


def write(path) -> None:
    """One whole write through the store (host:save, the test-seed actor: its `meta` is free): a new rev the session did not see."""
    CalStore(path).update("host:save", "a write the session did not see", lambda d: d.__setitem__("meta", {"writes": d.get("meta", {}).get("writes", 0) + 1}))


def open_session(path) -> Session:
    return Session.open(machsel.parse("emu"), scale=0.25, calib_path=str(path), emu=powered({"plant": "crude", "seed": 3}), prepare=False)


def cal_status(session) -> dict:
    """The data of a `cal.status` answered by the live session, through the handler the page's verb reaches."""
    sent: list[dict] = []
    live = SimpleNamespace(crank=None, session=session, _out=sent.append)
    calhandlers.read(live, "cal", {"type": "cal", "action": "status", "id": 1})
    return sent[0]["data"]


def test_applied_view_names_the_restart_only_when_the_file_moved():
    assert applied_view(4, 4) == {"applied_rev": 4, "stale": False, "applies": None}
    assert applied_view(5, 4) == {"applied_rev": 4, "stale": True, "applies": APPLY_NEXT}
    assert applied_view(None, None)["stale"] is False  # no store and no session applying one: nothing moved


def test_status_is_stale_after_a_store_write_and_applied_after_a_new_session(tmp_path, monkeypatch):
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(STORE))
    write(path)  # the first rev: the store has one before any session reads it
    monkeypatch.setenv("SP2_CALIBRATION", str(path))  # cal.status reads the environment's store
    s = open_session(path)
    try:
        opened = cal_status(s)
        assert opened["rev"] is not None and opened["applied_rev"] == opened["rev"]
        assert opened["stale"] is False and opened["applies"] is None
        write(path)
        moved = cal_status(s)
        assert moved["rev"] == opened["rev"] + 1 and moved["applied_rev"] == opened["rev"]
        assert moved["stale"] is True and moved["applies"] == APPLY_NEXT
    finally:
        s.close()
    s2 = open_session(path)  # a new session reads the store the write left
    try:
        applied = cal_status(s2)
        assert applied["applied_rev"] == moved["rev"] == applied["rev"]
        assert applied["stale"] is False and applied["applies"] is None
    finally:
        s2.close()
