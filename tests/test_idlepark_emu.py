"""The end of work (host/served/idlepark.py) through the hub on the emulated machine: a hold or a script left paused waits, parks at the park pose and
is released, and a fault during the wait holds. The rules one by one: tests/test_idlepark.py."""

import asyncio
import json

import pytest

from host.served import realpark
from host.session import holding
from host.session.scriptrun import ScriptRun

from tests.helpers import routine_cmd
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, pumping, run, until


@pytest.fixture(autouse=True)
def _own_state(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "SP2_STATE_DIR", str(tmp_path)
    )  # (the hold record and the park record are files of a hub's state directory)


@pytest.mark.usefixtures("patient_emulator")
def test_through_the_hub_a_hold_parks_and_releases_and_a_fault_holds(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            pumping(c)
            a = await c.ws_connect("/ws?role=agent")
            await next_msg(a, "hello", 120)
            live = hub.live

            async def say(**msg):
                await a.send_str(json.dumps(msg))

            await say(type="claim")
            await enable_on(a, live)
            await say(type="park", after=600)
            await until(lambda: (live.idle.view(live.session) or {}).get("after_s") == 600, 30)
            await say(type="claim")
            await say(type="park", after=2)
            await until(lambda: live.session.status().state == "off", 120)
            assert realpark.at_park(live.session.host.measured())

            await say(type="claim")
            await enable_on(a, live)
            await say(type="park", after=4)
            live.session.emulator.command("fault 2 lose_enable")  # (a drive loses its enable: the machine faults)
            await until(lambda: live.session.status().fault, 60)
            await asyncio.sleep(8.0)
            assert live.session.status().fault and live.session.status().state != "off"
            await a.close()

    run(go(), 240)


@pytest.mark.usefixtures("patient_emulator")
def test_through_the_hub_a_script_paused_by_a_page_that_left_is_parked_and_released(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            pumping(c)
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await a.send_str(json.dumps(routine_cmd(params={"secs": 6.0, "taper": 1.0})))
            await next_msg(a, "frame", timeout=90, mode="script")
            script = live.session.host.mode
            assert isinstance(script, ScriptRun)
            await a.send_str(json.dumps({"type": "script", "action": "pause"}))
            await a.send_str(json.dumps({"type": "park", "after": 3}))
            await until(lambda: script.progress.rate == 0.0 and live.idle.after == 3, 60)
            await a.close()
            await until(lambda: live.session.status().state == "off", 60)
            assert realpark.at_park(live.session.host.measured())

    run(go(), 240)
