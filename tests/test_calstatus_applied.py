"""cal.status says when the store has moved past the rev the live session applied (#924).

The hub reads the store when a session opens and never again, so a write leaves the session behind until a new one opens (APPLY_NEXT). These
tests drive the real `cal.status` handler on an emulator session opened on a flat store file: stale after a write, applied after a new session."""

import json

import pytest

from host.calrun import calhandlers
from host.calrun.calreads import APPLY_EMU, applied_view
from host.cal.calstore import CalStore
from host.rules.applied import APPLY_NEXT
from host.served.realsession import Session
from host.session import machsel
from tests.emufix import powered
from tests.livestub import live_stub
from tests.realws import emu_server, next_msg, pumping, run, until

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
    CalStore(path).update(
        "host:save",
        "a write the session did not see",
        lambda d: d.__setitem__("meta", {"writes": d.get("meta", {}).get("writes", 0) + 1}),
    )


def open_session(path) -> Session:
    return Session.open(
        machsel.parse("emu"),
        scale=0.25,
        calib_path=str(path),
        emu=powered({"plant": "crude", "seed": 3}),
        prepare=False,
    )


def cal_status(session) -> dict:
    """The data of a `cal.status` answered by the live session, through the handler the page's verb reaches."""
    sent: list[dict] = []
    live = live_stub(crank=None, session=session, _out=sent.append)
    calhandlers.read(live, "cal", {"type": "cal", "action": "status", "id": 1})
    return sent[0]["data"]


def test_applied_view_names_the_restart_only_when_the_file_moved():
    assert applied_view(4, 4) == {"applied_rev": 4, "stale": False, "applies": None}
    assert applied_view(5, 4) == {"applied_rev": 4, "stale": True, "applies": APPLY_NEXT}
    assert applied_view(None, None)["stale"] is False  # no store and no session applying one: nothing moved


def test_on_an_emulator_the_way_to_apply_is_its_own_and_a_session_with_no_file_says_so():
    """An agent on the emulator was told to restart the real hub on felix, beside an `applied_rev` of null it could not read."""
    assert applied_view(5, 4, "emu") == {"applied_rev": 4, "stale": True, "applies": APPLY_EMU}
    assert (
        applied_view(3, None, "emu")["applies"]
        == f"applied_rev null: the session found no file when it opened; {APPLY_EMU}"
    )
    assert "felix" not in APPLY_EMU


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


@pytest.mark.usefixtures("patient_emulator")
def test_sim_reset_is_what_applies_a_write_on_the_emulator(tmp_path, monkeypatch):
    """APPLY_EMU names `sim reset`: through the hub, a write leaves `cal status` stale and `sim reset` takes it in."""
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(STORE))
    write(path)
    monkeypatch.setenv("SP2_CALIBRATION", str(path))

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            pumping(c)
            a = await c.ws_connect("/ws?role=agent")
            await next_msg(a, "hello", 120)

            async def status() -> dict:
                await a.send_str(json.dumps({"type": "cal", "action": "status", "id": 1}))
                return (await next_msg(a, "cal", 60, action="status"))["data"]

            write(path)
            moved = await status()
            assert moved["stale"] and moved["applies"].endswith(APPLY_EMU), moved
            old = hub.live.session
            await a.send_str(json.dumps({"type": "claim"}))
            await a.send_str(json.dumps({"type": "sim", "action": "reset"}))
            await until(lambda: hub.live.session is not old and hub.live.session.applied.rev == moved["rev"], 120)
            after = await status()
            assert after["applied_rev"] == after["rev"] == moved["rev"] and not after["stale"], after
            await a.close()

    run(go(), 240)
