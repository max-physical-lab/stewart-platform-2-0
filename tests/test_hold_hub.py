"""The hold on the bench through the hub (host/session/leasing.py, holding.py), on the emulated machine: while one connection holds it others
are refused what the lease governs but may always Stop; a hold let go, or left to run out, releases the drives."""

import asyncio
import json
import sys

import pytest

from host.session import holding

from tests.realws import emu_server, enable_on, next_msg, pumping, run, until


async def say(ws, **msg):
    await ws.send_str(json.dumps(msg))


@pytest.mark.usefixtures("patient_emulator")
def test_only_the_holder_drives_and_a_released_hold_releases_the_drives(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            pumping(c)
            a = await c.ws_connect("/ws?role=agent&hold=h1")
            b = await c.ws_connect("/ws?role=agent")
            await next_msg(a, "hello", 120)
            await next_msg(b, "hello", 120)
            live = hub.live

            await say(a, type="hold", why="a REAL window", who="me", id="cli-1")
            took = await next_msg(a, "hold")
            assert took["ok"] and took["data"]["who"] == "me" and "id" not in took["data"]
            shown = (await (await c.get("/api/deploy")).json())["hold"]
            assert shown["who"] == "me" and shown["why"] == "a REAL window"

            await say(b, type="claim")
            assert "held by me (a REAL window)" in (await next_msg(b, "refused"))["message"]
            await say(b, type="power", action="release")
            assert "held by me" in (await next_msg(b, "refused"))["message"]
            await say(b, type="hold", why="mine now")
            assert "names no hold" in (await next_msg(b, "refused"))["message"]
            await say(b, type="power", action="stop")  # everybody's, whoever holds the bench
            await until(lambda: live.session.status().state == "stopped")

            await say(a, type="claim")
            await enable_on(a, live)
            await say(a, type="hold", action="renew", id="cli-2")
            assert (await next_msg(a, "hold", action="renew"))["ok"]
            await say(a, type="hold", action="release", id="cli-3")
            assert (await next_msg(a, "hold", action="release"))["data"] is None
            await until(lambda: live.session.status().state != "on", 30)
            assert not (tmp_path / holding.FILE).exists()

            await say(a, type="hold", why="left behind", ttl_s=8, id="cli-4")
            await next_msg(a, "hold", action=None)
            await say(a, type="claim")
            await enable_on(a, live)
            await next_msg(a, "error", 60, has="ran out")  # nobody renews it: it runs out
            assert holding.read(tmp_path / holding.FILE) is None
            assert live.session.status().state == "on"  # not a release: the drives stay enabled where they stand (#953)
            await a.close()
            await b.close()

    run(go(), 240)


@pytest.mark.usefixtures("patient_emulator")
def test_the_keeper_holds_while_its_command_runs_and_lets_go_after(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)
    monkeypatch.delenv(holding.ENV, raising=False)

    async def go():
        async with emu_server(booted=True) as (c, _, _live):
            holder = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "host.client.keeper",
                "--hub",
                str(c.server.make_url("")),
                "--id",
                "h9",
                "--who",
                "me",
                "--",
                sys.executable,
                "-c",
                f"import os, time; assert os.environ['{holding.ENV}'] == 'h9'; time.sleep(8)",
            )
            await until(lambda: (tmp_path / holding.FILE).exists(), 90)
            assert (await (await c.get("/api/deploy")).json())["hold"]["why"].startswith(sys.executable)  # no --why: the command says it
            assert await asyncio.wait_for(holder.wait(), 90) == 0
            assert not (tmp_path / holding.FILE).exists()

    run(go(), 240)
