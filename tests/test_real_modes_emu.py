"""The real machine's trial through the hub (08 §P5.5, the emu half): `{type: mode, mode: balance, secs, scale}` on the emulator served as
the hub serves it. Refused without secs and above the ladder's allowance; a 10 s S1 trial ends done and its evidence is in the emulator's
ladder (ladder.emu.json, never the real one). The emulator loads the simulator (lane n = 2) and needs the fresh assets: waits for the stamp."""

import json

from host import realmodes
from host.ladder import Ladder
from tests.realws import emu_server, next_msg, run, until


async def _leader(c, hub):
    ws = await c.ws_connect("/ws")
    me = (await next_msg(ws, "hello"))["you"]
    await ws.send_str(json.dumps({"type": "claim"}))
    await until(lambda: hub.lease.holder == me)
    return ws


async def _enabled(c, hub, live):
    """The leader with the machine on: a trial's own limits are checked after the readiness gate (realmodes.plan: power first)."""
    ws = await _leader(c, hub)
    await ws.send_str(json.dumps({"type": "power", "action": "enable"}))
    await until(lambda: live.session.status().state == "on", 60)
    return ws


def test_balance_without_secs_is_refused_and_nothing_starts():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance"}))
            assert "secs" in (await next_msg(a, "refused", re="mode"))["message"]
            assert live.trial is None
            await a.close()
    run(go(), 300)


def test_scale_above_the_allowance_is_refused_with_the_allowance(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10, "scale": 0.64}))
            assert "ladder allows at most 0.25" in (await next_msg(a, "refused", re="mode"))["message"]
            await a.close()
    run(go(), 300)


def test_a_10_s_s1_trial_ends_done_and_its_evidence_is_in_the_emulators_ladder(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            live.stage_max = "S1"
            a = await _enabled(c, hub, live)
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            t = await next_msg(a, "trial", timeout=120)
            assert t["ended"] == "done" and t["ok"] is True and t["stage"] == "S1"
            assert Ladder(realmodes.store_path("emu"), "emu").passed("S1", live.trial_sig)
            assert not realmodes.store_path("real").exists()  # the emulator never writes the real machine's ladder
            await a.close()
    run(go(), 400)
