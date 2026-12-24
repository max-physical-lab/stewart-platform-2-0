"""The idle park (host/served/idlepark.py) through the hub on the emulated machine: its own move is refused at install while somebody holds the bench, and a
hub stopped in the middle of a park leaves the drives holding."""

import asyncio
import json
import os
import select
from pathlib import Path

import numpy as np
import pytest

from host.base.rigdata import PARK_POSE
from host.base.eventlog import EventLog
from host.rtclient.env import Binary
from host.rtclient.machine import RtMachine
from host.served import realpark
from host.session import holding
from host.session.host import Hold

from tests.realws import emu_server, enable_on, next_msg, pumping, run, until
from tests.rtstub import sp2_daemon_binary


async def _on(c, hub):
    pumping(c)
    a = await c.ws_connect("/ws?role=agent")
    await next_msg(a, "hello", 120)
    live = hub.live

    async def say(**msg):
        await a.send_str(json.dumps(msg))

    await say(type="claim")
    await enable_on(a, live)
    return live, say


@pytest.mark.usefixtures("patient_emulator")
def test_the_idle_parks_move_is_refused_at_install_while_the_bench_is_held(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live, _say = await _on(c, hub)
            holding.take(holding.record_path(), "h1", "me", "hands on the plate")
            with pytest.raises(ValueError, match="not run: the bench is held by me"):
                await asyncio.to_thread(realpark.start, live, None, {})  # (what the idle park calls)
            assert isinstance(live.session.host.mode, Hold)

    run(go(), 240)


@pytest.mark.usefixtures("patient_emulator")
def test_a_hub_stopped_mid_park_leaves_the_drives_holding(monkeypatch):
    kept: dict = {}

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live, say = await _on(c, hub)
            z0 = live.session.host.measured()[2]
            await say(type="claim")
            await say(type="park")
            await until(lambda: live.session.host.measured()[2] > z0 + 10, 120)
            kept["early"] = live.session.status()
            await until(lambda: live.session.host.measured()[2] > z0 + 15, 120)
            s = live.session
            kept.update(emulator=s.emulator, end=s.emulator.close, clock=s.clock, asked=s.status())
            stop = s.machine.close

            def stopping(*a, **k):
                snap = s.machine.client.latest_telemetry()  # (as the hub tells the drives stop)
                kept.update(sent=s.machine.to_status(snap), sent_at=snap.link_s, z_left=float(s.host.measured()[2]))
                # the session's close unlinks its clock file (realsession.py close): the board's time lives in it, so keep its bytes for the reopen
                kept["clock_bytes"] = Path(s.clock.path).read_bytes()
                stop(*a, **k)
                kept["taken_at"] = s.log.events("stop")[-1]["t"]

            monkeypatch.setattr(s.machine, "close", stopping)
            monkeypatch.setattr(s.emulator, "close", lambda: None)  # the board outlives this hub, as a G474 does
            monkeypatch.setattr(s.clock, "detach", lambda: None)

    run(go(), 240)  # (leaving the server shuts the hub down)
    emu, clock, asked, sent = kept["emulator"], kept["clock"], kept["asked"], kept["sent"]
    Path(clock.path).write_bytes(
        kept["clock_bytes"]
    )  # (the file the hub's close removed, as the board's clock: the reopen reads it, #1303)
    try:
        assert kept["z_left"] < PARK_POSE[2] - 20, kept["z_left"]  # stopped on the way, not at the park's end
        fd = os.open(
            emu.device, os.O_RDWR | os.O_NOCTTY
        )  # no host: the line is only emptied, or the emulated board waits on it and its time stands
        end = clock.now() + 10.0
        while clock.now() < end:
            if select.select([fd], [], [], 0.05)[0]:
                os.read(fd, 4096)
        os.close(fd)
        m = RtMachine(
            emu.device,
            emu.calib,
            Binary("env", sp2_daemon_binary(), present=True),
            clock=clock,
            log=EventLog(clock=clock),
            link_timeout=0.5,
        ).open()
        try:
            first = m.status()
            clock.sleep(5.0)
            later = m.status()
        finally:
            m.close()
        deg = lambda a, b: float(np.degrees(np.abs(b.q - a.q)).max())
        early = kept["early"]
        # on its way until the board took the stop, however long this computer was about it: not the stop's distance
        carried = deg(early, sent) / (sent.now - early.now) * (kept["taken_at"] - kept["sent_at"])
        print(
            f"mid-park restart: asked to shut down at {asked.now:.2f}, stop sent {sent.now:.2f} (+{deg(asked, sent):.2f} deg), "
            f"next host at {first.now:.2f}: {first.state}, {deg(sent, first):.2f} deg on ({carried:.2f} before the stop was taken), then {deg(first, later):.2f} deg in 5 s"
        )
        assert first.now - sent.now > 8.0  # the board ran on with no host
        assert (first.state, later.state) == ("stopped", "stopped") and later.drives == ("on",) * 6  # never released
        assert (
            deg(first, later) < 0.1 and deg(sent, first) - carried < 3.0
        )  # came to rest where it was stopped, and stands
    finally:
        kept["end"]()
