"""The served machine's Stream and ranges on the simulation's wall (host/served/realwall.py), through the ws on the emulator: the sliders' ranges
answer (they were SIM-only: no bands on the real machine, 11-30), a stream target inside the space is followed, and one past the wall is
followed only to where the walk stopped (the frame's `limit` says why), never into a part."""

import json
import time

import numpy as np

from host.cal.calibrate import HOME

from tests.realws import claimed_ws, emu_server, enable_on, frame_where, fresh, next_msg, run, until


STOOD = 0.2  # link s of frames with one setpoint: ten of the daemon's telemetry frames, the setpoint's own rate (a page's frames repeat it)


async def stands(ws) -> None:
    """The plate at rest: from now on its setpoint is the same through STOOD, by the comparison a start is held to (host/served/reallive.py
    drive). `mode stream` is said before its hold has settled, and a start certified meanwhile is refused as a machine that moved (#1833)."""
    now, first = time.perf_counter(), None

    def stood(f) -> bool:
        nonlocal first
        if not fresh(f, now):
            return False
        if first is None or not np.allclose(f["host"]["setpoint"], first["host"]["setpoint"]):
            first = f
        return f["t"] - first["t"] >= STOOD

    await frame_where(ws, stood, 60)


def test_ranges_answer_and_a_stream_stops_at_the_wall():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            home = [float(x) for x in HOME]
            await a.send_str(json.dumps({"type": "ranges", "pose": home}))
            r = await next_msg(a, "ranges", timeout=120)
            assert len(r["lo"]) == 6 and len(r["hi"]) == 6 and r["lo"][2] < home[2] < r["hi"][2]
            await enable_on(a, live, 30)
            wall = live.wall
            assert wall is not None  # (the platform rig's: host/served/realbuild.py attach)
            await a.send_str(json.dumps({"type": "mode", "mode": "stream"}))
            await until(lambda: live.session.mode == "stream", 30)
            up = [home[0], home[1], home[2] + 5.0, 0, 0, 0]
            await stands(a)
            await a.send_str(json.dumps({"type": "stream", "target": up}))
            await frame_where(a, lambda f: (st := f["host"]["stream"]) and np.allclose(st["target"], up), 60)  # taken
            await until(lambda: abs(live.session.host.setpoint[2] - up[2]) < 0.05, 60)
            far = [home[0] + 500.0, home[1], home[2] + 5.0, 0, 0, 0]  # far past the wall in x
            await a.send_str(json.dumps({"type": "stream", "target": far}))
            f = await next_msg(a, "frame", timeout=60, has=None)
            await until(lambda: wall.limit is not None, 60)
            await until(lambda: not wall.walking, 60)
            x = float(live.session.host.setpoint[0])
            assert x < home[0] + 500.0 - 1.0 and np.isfinite(x)  # stopped short: never followed past the wall
            f = await frame_where(
                a, lambda fr: fr["host"]["limit"] is not None, timeout=30
            )  # (frames queued before the wait say none yet)
            assert "walking" in f["host"]
            await a.close()

    run(go(), 400)
