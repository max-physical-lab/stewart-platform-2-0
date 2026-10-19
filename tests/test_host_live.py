"""The live session (host/live.py), its server (host/server.py) and the recorder (host/record.py)."""

import asyncio
import json
import time

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from host import world
from host.live import Live
from host.record import record, write_index
from host.server import make_app


@pytest.fixture(scope="module")
def live(rig_json):
    """A session driven by hand, without its thread: commands, then simulated time."""
    s = Live(rig_json, (out := []).append, powered=True, seed=0)  # booted, on at pose 0
    s.out = out
    return s


def _run(live: Live, seconds: float) -> dict:
    live.runner.advance(live.plant.t + seconds)
    live._power()  # as the session loop does after each chunk
    return live._frame()


def test_a_streamed_target_is_reached(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "pose": [10, 0, 5, 0, 3, 0]})
    f = _run(live, 0.6)
    assert set(f) == {"type", "w", "host", "sim"}  # w: sent at (web/control/playout.js)
    assert np.allclose(f["host"]["setpoint"], [10, 0, 5, 0, 3, 0], atol=1e-3)
    assert np.abs(np.subtract(f["sim"]["world"], f["host"]["setpoint"])).max() < 0.05
    assert np.abs(np.subtract(f["host"]["pose"], f["sim"]["world"])).max() < 0.05  # encoders + FK


def test_switching_stream_and_move_keeps_the_motion_going(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "pose": [0, 0, 0, 0, 0, 0]}, page=7)
    _run(live, 0.8)
    live._apply({"type": "stream", "pose": [20, 0, 0, 0, 0, 0]}, page=7)
    _run(live, 0.1)
    v = live.motion.filter.v.copy()
    assert v[0] > 10  # mm/s, on its way
    live._apply({"type": "mode", "mode": "move"})
    assert np.array_equal(live.motion.filter.v, v)  # not reset to rest
    f = _run(live, 0.0)
    assert f["host"]["target"][0] == 20 and f["host"]["targetBy"] == 7
    with pytest.raises(ValueError, match="still moving"):
        live._apply({"type": "move", "target": [0] * 6, "speed": 1})
    with pytest.raises(ValueError, match="switch to Stream"):
        live._apply({"type": "stream", "pose": [0] * 6})
    while live.motion.filter.moving():
        _run(live, 0.1)
    live._apply({"type": "move", "target": [0, 0, 0, 8, 0, 0], "speed": 1}, page=8)  # inside the motion space
    _run(live, 0.05)
    live._apply({"type": "mode", "mode": "stream"})  # mid-move: the move carries on, the stream starts at its end
    live._apply({"type": "stream", "pose": [0, 0, 0, 10, 0, 0]}, page=8)
    assert live.motion.plan is not None and np.array_equal(live.held, [0, 0, 0, 10, 0, 0])  # no chord from mid-move
    _run(live, 1.0)  # the move ends: the held target streamed from there
    assert np.array_equal(live.motion.target(), [0, 0, 0, 10, 0, 0])
    _run(live, 1.0)
    assert np.allclose(live.host.setpoint, [0, 0, 0, 10, 0, 0], atol=1e-6)


def test_go_plans_a_move_and_reports_it_to_the_page_that_asked(live):
    live._apply({"type": "mode", "mode": "move"})
    while live.motion.filter.moving():
        _run(live, 0.1)
    live.out.clear()
    live._apply({"type": "move", "target": [0, 0, 0, 0, 0, 0], "speed": 1}, page=3)
    planned = [m for m in live.out if m["type"] == "planned"]
    assert planned and planned[0]["T"] > 0 and planned[0]["to"] == 3
    assert _run(live, 0.01)["host"]["move"]["progress"] > 0
    f = _run(live, planned[0]["T"] + 0.1)
    assert f["host"]["move"] is None and np.allclose(f["host"]["setpoint"], 0, atol=1e-9)


def test_a_script_goes_home_first_then_runs(live):
    live._apply({"type": "mode", "mode": "script"})
    live._apply({"type": "script", "name": "heave"})
    f = _run(live, live.host.mode.home.T + 0.6)  # its planned move home, then the 0.5 s rise
    assert f["host"]["script"]["name"] == "heave" and f["host"]["setpoint"][2] == pytest.approx(live.plant.home[2] + 20)
    live._apply({"type": "mode", "mode": "idle"})
    with pytest.raises(ValueError, match="switch to Script"):
        live._apply({"type": "script", "name": "sway"})


def test_balance_catches_an_aimed_drop_and_reports_its_camera(live):
    h = live.hello()
    assert h["sim"]["drop"] == {"r_mm": 60.0, "height_mm": [10.0, 40.0], "v_max_mm_s": pytest.approx(141.42, abs=0.01)}
    assert h["balance"]["tiltMax"] == min(12, live.plant.tilt_cap) and h["sim"]["landed_mm"] > 0 and h["sim"]["dwell"] > 0 and h["home"][2] > 0
    live._apply({"type": "mode", "mode": "balance"})
    assert _run(live, 0.0)["host"]["cam"] is None  # no frame yet
    assert np.allclose(_run(live, 0.8)["host"]["setpoint"], live.plant.home, atol=1e-3)  # moved home, balancing
    live._apply({"type": "sim", "action": "drop", "xy": [30, 20], "height": 25, "v": [50, -50]})
    b = live.plant.ball_state()
    assert np.allclose(b["pos"], [30, 20, 25], atol=0.5) and np.allclose(b["world_vel"][:2], [50, -50])
    f = _run(live, 2.5)
    assert f["sim"]["ball"] is not None and f["host"]["est"] is not None
    cam = f["host"]["cam"]
    assert f["host"]["t"] - cam["t"] < 0.05 and len(cam["px"]) == 2  # seen, a frame ago
    b = live.plant.ball_state()["pos"]
    assert np.hypot(*b[:2]) < 5 and abs(b[2]) < 0.5  # on the plate, near the center
    for aim in ({"xy": [0, 0], "height": 25},
                {"xy": [0, 0], "height": "25", "v": [0, 0]}, {"xy": [0, float("nan")], "height": 25, "v": [0, 0]},
                {"xy": [0, 0, 0], "height": 25, "v": [0, 0]}, {"xy": [0, 0], "height": True, "v": [0, 0]}):
        with pytest.raises(ValueError):  # not a drop; one beyond Balance's verified drops goes (test_a_throw...)
            live._apply({"type": "sim", "action": "drop", **aim})
    live._apply({"type": "sim", "action": "remove"})
    assert _run(live, 0.01)["sim"]["ball"] is None
    assert _run(live, 0.3)["host"]["est"] is not None  # not seen for a moment: still believed
    f = _run(live, 0.3)
    assert f["host"]["est"] is None and f["host"]["cam"]["px"] is None  # forgotten after 0.5 s unseen
    assert np.abs(_run(live, 1.5)["host"]["setpoint"][3:5]).max() < 1e-6  # nothing to balance: level
    live._apply({"type": "mode", "mode": "stream"})
    assert "cam" not in _run(live, 0.0)["host"]  # only Balance has a camera to report


def test_a_throw_is_told_to_every_page_and_a_preview_to_its_own(live):
    live.out.clear()
    live._apply({"type": "sim", "action": "preview", "aim": [0, 0], "height": 800, "distance": 1500, "elevation": 10},
                page=3)
    (pre,) = live.out
    assert pre["type"] == "preview" and pre["to"] == 3 and pre["throw"]["landing"]["onPlate"] and "id" not in pre["throw"]
    live._apply({"type": "sim", "action": "drop", "xy": [50, 40], "height": 60, "v": [150, 0]})  # beyond DROP: thrown
    (t,) = [m for m in live.out if m["type"] == "throw"]
    assert not t["throw"]["verified"] and t["throw"]["id"] == live.throw["id"] and t["throw"]["kind"] == live.ball
    assert live.hello()["sim"]["throw"] == t["throw"] and _run(live, 0.01)["sim"]["throw"] == t["throw"]["id"]
    live._apply({"type": "sim", "action": "throw", "p": [3000, 0, 400], "v": [0, 0, 0]})  # misses: falls to the table
    fell = []
    for _ in range(12):  # 0.4 m above the plate top, the table ~0.27 m below it: ~0.4 s
        _run(live, 0.05)
        if world.fell(live.plant):
            fell.append(live.plant.t)
            break
    assert fell and 0.3 < fell[0] - live.throw["t"] < 0.5 and not live.plant.placed


def test_a_cold_machine_lies_off_until_enabled_and_falls_back_when_released(rig_json):
    s = Live(rig_json, lambda m: None, seed=0)
    f = _run(s, 0.05)
    assert f["host"]["power"]["state"] == "off" and f["sim"]["world"][2] < -15  # on its stops
    with pytest.raises(ValueError, match="off: Enable"):
        s._apply({"type": "mode", "mode": "stream"})
    s._apply({"type": "power", "action": "enable"})
    f = _run(s, 0.2)
    assert f["host"]["power"] == {"state": "on", "drives": ["on"] * 6, "fault": None, "clearable": False} and f["host"]["mode"] == "idle"
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": [0] * 6, "speed": 1})
    assert abs(_run(s, 1.5)["sim"]["world"][2]) < 0.05  # home
    s._apply({"type": "power", "action": "stop"})
    f = _run(s, 0.2)
    assert f["host"]["power"]["state"] == "stopped" and f["host"]["mode"] == "idle"
    s._apply({"type": "power", "action": "release"})
    f = _run(s, 1.0)
    assert f["host"]["power"]["state"] == "off" and f["sim"]["world"][2] < -15  # fell back
    assert abs(f["host"]["pose"][2] - f["sim"]["world"][2]) < 0.1  # the host's encoders follow it down
    with pytest.raises(ValueError, match="not while off"):
        s._apply({"type": "power", "action": "release"})


def test_bad_commands_are_refused(live):
    for msg, match in (({"type": "mode", "mode": "fly"}, "mode"), ({"type": "sim", "action": "zap"}, "ball action"),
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
            while not {"frame", "refused"} <= seen:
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


def _script(live, name):
    live._apply({"type": "mode", "mode": "script"})
    live._apply({"type": "script", "name": name})
    run = live.host.mode
    return run, run.t0 + run.home.T


def test_a_script_from_anywhere_goes_home_and_its_push_lands_on_time(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "pose": [15, 0, 5, 0, 0, 0]})
    _run(live, 0.5)
    run, start = _script(live, "push")
    assert run.home.T > 0  # a real move home from (15, 0, 5)
    live.runner.advance(start + 0.05)
    assert np.allclose(live.host.setpoint, live.plant.home, atol=1e-6) and not live.plant.wrench.any()
    live.runner.advance(start + 0.2)
    assert live.plant.wrench[0] == 10  # the push, 0.1–0.6 s into the script
    live.runner.advance(start + 0.65)
    assert not live.plant.wrench.any()


def test_a_stopped_or_replaced_script_takes_its_push_with_it(live):
    _, start = _script(live, "push")
    live.runner.advance(start + 0.05)
    live._apply({"type": "stopScript"})
    live.runner.advance(start + 0.3)
    assert not live.plant.wrench.any()  # its start event found the script gone
    _, start = _script(live, "push")
    live.runner.advance(start + 0.3)
    _script(live, "heave")  # mid-push
    live.runner.advance(live.plant.t + 1.0)
    assert not live.plant.wrench.any()


def test_a_bad_command_changes_nothing(live):
    live._apply({"type": "mode", "mode": "stream"})
    before = live.ball, live.plant
    for msg in ({"type": "sim", "action": "kind", "kind": "bogus"}, {"type": "stream", "pose": [1, 2, 3]},
                {"type": "stream", "pose": [0, 0, float("nan"), 0, 0, 0]}, {"type": "stream", "pose": "home"}):
        with pytest.raises(ValueError):
            live._apply(msg)
    assert (live.ball, live.plant) == before
    live._apply({"type": "mode", "mode": "move"})
    with pytest.raises(ValueError, match="speed"):
        live._apply({"type": "move", "target": [0] * 6, "speed": 2})
    assert "load" in _run(live, 0.01)["sim"] and len(_run(live, 0.01)["sim"]["load"]) == 6


def test_a_malformed_command_is_answered_and_the_session_goes_on(rig_json):
    out = []
    s = Live(rig_json, out.append, seed=0)
    s.start()
    try:
        for msg in ([1, 2], {"mode": "stream"}, {"type": "move"}, {"type": "sim", "action": "timescale", "k": "nan"}):
            s.command(msg)
        deadline = time.time() + 10
        while sum(m["type"] == "refused" for m in out) < 4 and time.time() < deadline:
            time.sleep(0.05)
        refused = [m for m in out if m["type"] == "refused"]
        assert len(refused) == 4 and not any(m["type"] == "error" for m in out), out
        assert [m["re"] for m in refused] == [None, None, "move", "sim"]
        assert s.thread.is_alive()
    finally:
        s.stop()
    n = len(out)
    s.emit({"type": "frame"})
    assert len(out) == n and not s.thread.is_alive()  # a stopped session says nothing more, steps no more


def test_only_this_computers_pages_reach_the_machine():
    hs = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
          "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            here = f"{c.host}:{c.port}"
            for headers in ({"Origin": "http://evil.example"},  # another site's page
                            {"Host": f"evil.example:{c.port}", "Origin": f"http://evil.example:{c.port}"}):  # rebound
                assert (await c.get("/ws", headers={**hs, **headers})).status == 403
            ws = await c.ws_connect("/ws", headers={"Origin": f"http://{here}"})  # the page itself
            assert json.loads((await ws.receive(timeout=30)).data)["type"] == "hello"
            await ws.send_str('{"type": "stream", "pose": [NaN, 0, 0, 0, 0, 0]}')
            while (m := json.loads((await ws.receive(timeout=10)).data))["type"] != "refused":
                pass
            assert "not a number" in m["message"]
            await ws.close()
    asyncio.run(go())


def test_a_stop_with_no_script_running_is_refused(live):
    live._apply({"type": "mode", "mode": "balance"})
    with pytest.raises(ValueError, match="no script"):
        live._apply({"type": "stopScript"})
    assert live.mode == "balance" and type(live.host.mode).__name__ == "Balance"


def test_an_answer_goes_to_the_page_that_asked_only():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            a, b = await c.ws_connect("/ws"), await c.ws_connect("/ws")
            ha, hb = [json.loads((await w.receive(timeout=30)).data) for w in (a, b)]
            assert ha["type"] == hb["type"] == "hello" and ha["you"] != hb["you"]
            await a.send_str(json.dumps({"type": "teleport"}))
            while (m := json.loads((await a.receive(timeout=10)).data))["type"] != "refused":
                pass
            assert m["to"] == ha["you"] and m["re"] == "teleport"
            for _ in range(20):  # b sees frames, never a's refusal
                assert json.loads((await b.receive(timeout=10)).data)["type"] == "frame"
            await a.close()
            await b.close()
    asyncio.run(go())


def test_a_new_ball_whose_mode_fails_keeps_the_old_machine(live, monkeypatch):
    live._apply({"type": "mode", "mode": "balance"})
    plant, ball = live.plant, live.ball

    def broken(*a, **k):
        raise RuntimeError("no balancer")
    monkeypatch.setattr("host.live.Balancer", broken)
    with pytest.raises(RuntimeError):
        live._apply({"type": "sim", "action": "kind", "kind": "pingpong" if ball == "golf" else "golf"})
    assert live.plant is plant and live.ball == ball and live.mode == "balance"
