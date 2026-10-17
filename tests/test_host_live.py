"""The live session (host/live.py), its server (host/server.py) and the recorder (host/record.py)."""

import asyncio
import json
import time

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from host.live import Live
from host.record import record, write_index
from host.server import make_app


@pytest.fixture(scope="module")
def live(rig_json):
    """A session driven by hand, without its thread: commands, then simulated time."""
    out = []
    s = Live(rig_json, out.append)
    s.out = out
    return s


def _run(live: Live, seconds: float) -> dict:
    live.runner.advance(live.plant.t + seconds)
    return live._frame()


def test_a_streamed_target_is_reached(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "pose": [10, 0, 5, 0, 3, 0]})
    f = _run(live, 0.6)
    assert set(f) == {"type", "host", "sim"}
    assert np.allclose(f["host"]["setpoint"], [10, 0, 5, 0, 3, 0], atol=1e-3)
    assert np.abs(np.subtract(f["sim"]["world"], f["host"]["setpoint"])).max() < 0.05
    assert np.abs(np.subtract(f["host"]["pose"], f["sim"]["world"])).max() < 0.05  # encoders + FK


def test_go_plans_a_move_and_reports_it(live):
    live._apply({"type": "mode", "mode": "move"})
    live.out.clear()
    live._apply({"type": "move", "target": [0, 0, 0, 0, 0, 0], "speed": 1})
    planned = [m for m in live.out if m["type"] == "planned"]
    assert planned and planned[0]["T"] > 0
    assert _run(live, 0.01)["host"]["move"]["progress"] > 0
    f = _run(live, planned[0]["T"] + 0.1)
    assert f["host"]["move"] is None and np.allclose(f["host"]["setpoint"], 0, atol=1e-9)


def test_a_script_goes_home_first_then_runs(live):
    live._apply({"type": "mode", "mode": "script"})
    live._apply({"type": "script", "name": "heave"})
    f = _run(live, 0.9)
    assert f["host"]["script"]["name"] == "heave" and f["host"]["setpoint"][2] == pytest.approx(20, abs=1e-6)
    live._apply({"type": "mode", "mode": "idle"})
    with pytest.raises(ValueError, match="switch to Script"):
        live._apply({"type": "script", "name": "sway"})


def test_balance_keeps_a_dropped_ball(live):
    live._apply({"type": "mode", "mode": "balance"})
    live._apply({"type": "sim", "action": "drop"})
    f = _run(live, 2.5)
    assert f["sim"]["ball"] is not None and f["host"]["est"] is not None
    b = live.plant.ball_state()["pos"]
    assert np.hypot(*b[:2]) < 5 and abs(b[2]) < 0.5  # on the plate, near the center
    live._apply({"type": "sim", "action": "remove"})
    assert _run(live, 0.01)["sim"]["ball"] is None


def test_bad_commands_are_refused(live):
    for msg, match in (({"type": "mode", "mode": "fly"}, "mode"), ({"type": "sim", "action": "zap"}, "sim action"),
                       ({"type": "teleport"}, "unknown command")):
        with pytest.raises(ValueError, match=match):
            live._apply(msg)


def test_the_server_serves_pages_and_a_live_session():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get("/control.html")
            assert r.status == 200 and r.headers["Cache-Control"] == "no-cache"
            ws = await c.ws_connect("/ws")
            hello = json.loads((await ws.receive(timeout=30)).data)
            assert hello["type"] == "hello" and "sway" in hello["scripts"]
            await ws.send_str(json.dumps({"type": "mode", "mode": "fly"}))
            seen = set()
            while not {"frame", "error"} <= seen:
                seen.add(json.loads((await ws.receive(timeout=10)).data)["type"])
            await ws.close()
    asyncio.run(go())


def test_a_recorded_run_has_what_the_replay_page_draws(tmp_path):
    rec = record("golf", "offset")
    n = len(rec["t"])
    assert n > 100 and all(len(rec[k]) == n for k in ("pose", "setpoint", "ball_pos", "ball_quat", "truth", "est"))
    assert rec["metrics"]["settle"] is not None and rec["frames"] and rec["t"][0] >= 0
    assert all(0 <= f[0] < f[1] for f in rec["frames"])  # exposure after the release, ready after it
    (tmp_path / "golf-offset.json").write_text(json.dumps(rec))
    write_index(tmp_path)
    assert json.loads((tmp_path / "index.json").read_text())[0]["name"] == "golf-offset"


def test_a_script_from_anywhere_goes_home_and_its_push_lands_on_time(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "pose": [15, 0, 5, 0, 0, 0]})
    _run(live, 0.5)
    live._apply({"type": "mode", "mode": "script"})
    live._apply({"type": "script", "name": "push"})
    run = live.host.mode
    start = run.t0 + run.home.T
    assert run.home.T > 0  # a real move home from (15, 0, 5)
    live.runner.advance(start + 0.05)
    assert np.allclose(live.host.setpoint, 0, atol=1e-6) and not live.plant.wrench.any()
    live.runner.advance(start + 0.2)
    assert live.plant.wrench[0] == 10  # the push, 0.1–0.6 s into the script
    live._apply({"type": "stopScript"})
    live.runner.advance(start + 0.7)
    assert not live.plant.wrench.any()  # stopped: its end event leaves the next mode alone


def test_a_malformed_command_is_answered_and_the_session_goes_on(rig_json):
    out = []
    s = Live(rig_json, out.append)
    s.start()
    try:
        for msg in ([1, 2], {"mode": "stream"}, {"type": "move"}, {"type": "sim", "action": "timescale", "k": "nan"}):
            s.command(msg)
        deadline = time.time() + 10
        while sum(m["type"] == "error" for m in out) < 4 and time.time() < deadline:
            time.sleep(0.05)
        errors = [m for m in out if m["type"] == "error"]
        assert len(errors) == 4 and not any(m.get("fatal") for m in errors), errors
        assert s.thread.is_alive()
    finally:
        s.stop()
    n = len(out)
    s.emit({"type": "frame"})
    assert len(out) == n  # a stopped session says nothing more


def test_a_page_from_another_origin_is_refused():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get("/ws", headers={"Origin": "http://evil.example", "Upgrade": "websocket",
                                            "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
                                            "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="})
            assert r.status == 403
    asyncio.run(go())
