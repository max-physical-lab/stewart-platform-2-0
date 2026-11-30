"""The live session (host/live.py), its server (host/server.py) and the recorder (host/record.py)."""

import asyncio
import json
import time

import numpy as np
import pytest
from aiohttp import WSCloseCode, WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from hwc import run as hwcrun

from host.live import Live
from host import robotjson
from host.record import write_doc
from host.server import make_app
from tests.session import Logged, drive
from tests.built import SAG_TOL, held


@pytest.fixture(scope="module")
def live(rig_json):
    """A session driven by hand, without its thread: commands, then simulated time."""
    s = Logged(rig_json, (out := []).append, powered=True, seed=0)  # booted, on at pose 0
    s.out = out
    return s


def test_a_streamed_target_is_reached(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "target": [10, 0, 5, 0, 3, 0]})
    f = drive(live, 0.6)
    assert set(f) == {"type", "t", "w", "q", "base", "mode", "paused", "k", "rt", "driver", "lease", "power_can", "machine", "shadow", "host",
                      "sim"}  # hwc/1 on top; w: sent at (web/control/playout.js); the rest: tests/test_wire_golden.py FRAME_ADDED
    assert np.allclose(f["host"]["setpoint"], [10, 0, 5, 0, 3, 0], atol=1e-3)
    assert np.abs(np.subtract(f["base"]["pose"], held(f["host"]["setpoint"]))).max() < SAG_TOL
    assert np.abs(np.subtract(f["host"]["pose"], f["base"]["pose"])).max() < 0.05  # encoders + FK


def test_switching_stream_and_move_keeps_the_motion_going(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "target": [0, 0, 0, 0, 0, 0]}, page=7)
    drive(live, 0.8)
    live._apply({"type": "stream", "target": [20, 0, 0, 0, 0, 0]}, page=7)
    drive(live, 0.1)
    v = live.motion.filter.v.copy()
    assert v[0] > 10  # mm/s, on its way
    live._apply({"type": "mode", "mode": "move"})
    assert np.array_equal(live.motion.filter.v, v)  # not reset to rest
    f = drive(live, 0.0)
    assert f["host"]["target"][0] == 20 and f["host"]["targetBy"] == 7
    with pytest.raises(ValueError, match="still moving"):
        live._apply({"type": "move", "target": [0] * 6, "speed": 1})
    with pytest.raises(ValueError, match="switch to Stream"):
        live._apply({"type": "stream", "target": [0] * 6})
    while live.motion.filter.moving():
        drive(live, 0.1)
    live._apply({"type": "move", "target": [0, 0, 0, 8, 0, 0], "speed": 1}, page=8)  # inside the motion space
    drive(live, 0.05)
    live._apply({"type": "mode", "mode": "stream"})  # mid-move: the move carries on, the stream starts at its end
    live._apply({"type": "stream", "target": [0, 0, 0, 10, 0, 0]}, page=8)
    assert live.motion.plan is not None and np.array_equal(live.held, [0, 0, 0, 10, 0, 0])  # no chord from mid-move
    drive(live, 1.0)  # the move ends: the held target streamed from there
    assert np.array_equal(live.motion.target(), [0, 0, 0, 10, 0, 0])
    drive(live, 1.0)
    assert np.allclose(live.host.setpoint, [0, 0, 0, 10, 0, 0], atol=1e-6)


def test_go_plans_a_move_and_reports_it_to_the_page_that_asked(live):
    """From home to 5 mm above it: the module's session is shared, and xdist spreads its tests
    over workers (pytest -n auto), so where an earlier test left it is no start (a Go to pose 0
    from pose 0 plans T = 0)."""
    home, up = live.plant.home, live.plant.home + [0, 0, 5, 0, 0, 0]
    live._apply({"type": "mode", "mode": "move"})
    while live.motion.filter.moving():
        drive(live, 0.1)
    live._apply({"type": "move", "target": home.tolist(), "speed": 1}, page=3)
    drive(live, live.motion.plan.T + 0.1 if live.motion.plan else 0.1)
    live.out.clear()
    live._apply({"type": "move", "target": up.tolist(), "speed": 1}, page=3)
    planned = [m for m in live.out if m["type"] == "planned"]
    assert planned and planned[0]["T"] > 0 and planned[0]["to"] == 3
    assert drive(live, 0.01)["host"]["move"]["progress"] > 0
    f = drive(live, planned[0]["T"] + 0.1)
    assert f["host"]["move"] is None and np.allclose(f["host"]["setpoint"], up, atol=1e-9)


def test_a_script_goes_home_first_then_runs(live):
    live._apply({"type": "mode", "mode": "script"})
    live._apply({"type": "script", "name": "heave"})
    f = drive(live, live.host.mode.home.T + 0.6)  # its planned move home, then the 0.5 s rise
    assert f["host"]["script"]["name"] == "heave" and f["host"]["setpoint"][2] == pytest.approx(live.plant.home[2] + 20)
    live._apply({"type": "mode", "mode": "idle"})
    live._apply({"type": "script", "name": "sway"})  # modeless (04 P1.4): a Run from another mode enters Script
    assert live.mode == "script"


def test_a_cold_machine_lies_off_until_enabled_and_falls_back_when_released(rig_json):
    s = Live(rig_json, lambda m: None, seed=0)
    f = drive(s, 0.05)
    assert f["host"]["power"]["state"] == "off" and f["base"]["pose"][2] < -15  # on its stops
    with pytest.raises(ValueError, match="off: Enable"):
        s._apply({"type": "mode", "mode": "stream"})
    s._apply({"type": "power", "action": "enable"})
    f = drive(s, 0.2)
    assert f["host"]["power"] == {"state": "on", "drives": ["on"] * 6, "fault": None, "clearable": False} and f["host"]["mode"] == "idle"
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": [0] * 6, "speed": 1})
    assert abs(drive(s, 1.5)["base"]["pose"][2] - held(np.zeros(6))[2]) < SAG_TOL  # pose 0, less the sag
    s._apply({"type": "power", "action": "stop"})
    f = drive(s, 0.2)
    assert f["host"]["power"]["state"] == "stopped" and f["host"]["mode"] == "idle"
    s._apply({"type": "power", "action": "release"})
    f = drive(s, 1.0)
    assert f["host"]["power"]["state"] == "off" and f["base"]["pose"][2] < -15  # fell back
    assert abs(f["host"]["pose"][2] - f["base"]["pose"][2]) < 0.1  # the host's encoders follow it down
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


def test_a_recorded_run_has_what_the_replay_page_draws(tmp_path, golf_offset_run, rig_json):
    rec = golf_offset_run  # evals.record.record('golf', 'offset'): tests/conftest.py (hwc.run/1)
    n = len(rec["t"])
    assert hwcrun.check(rec, robotjson.robot_of(rig_json)) == []  # one entry per sample in q, base and every extra array
    assert n > 100 and all(len(rec["extra"][k]) == n for k in ("setpoint", "ball_pos", "ball_quat", "truth", "est"))
    assert rec["meta"]["metrics"]["settle"] is not None and rec["meta"]["frames"] and rec["t"][0] >= 0
    assert all(0 <= f[0] < f[1] for f in rec["meta"]["frames"])  # exposure after the release, ready after it
    write_doc(tmp_path, rec)
    hwcrun.write_index(tmp_path)
    assert json.loads((tmp_path / "index.json").read_text())[0]["name"] == "golf-offset"


def _script(live, name):
    live._apply({"type": "mode", "mode": "script"})
    live._apply({"type": "script", "name": name})
    run = live.host.mode
    return run, run.t0 + run.home.T


def test_a_script_from_anywhere_goes_home_and_its_push_lands_on_time(live):
    live._apply({"type": "mode", "mode": "stream"})
    live._apply({"type": "stream", "target": [15, 0, 5, 0, 0, 0]})
    drive(live, 0.5)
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
    for msg in ({"type": "sim", "action": "kind", "kind": "bogus"}, {"type": "stream", "target": [1, 2, 3]},
                {"type": "stream", "target": [0, 0, float("nan"), 0, 0, 0]}, {"type": "stream", "target": "home"}):
        with pytest.raises(ValueError):
            live._apply(msg)
    assert (live.ball, live.plant) == before
    live._apply({"type": "mode", "mode": "move"})
    with pytest.raises(ValueError, match="speed"):
        live._apply({"type": "move", "target": [0] * 6, "speed": 2})
    assert "load" in drive(live, 0.01)["sim"] and len(drive(live, 0.01)["sim"]["load"]) == 6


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
            for bad, why in (('{"type": "stream", "target": [NaN, 0, 0, 0, 0, 0]}', "not a number"),
                             ("[" * 20_000 + "]" * 20_000, "not JSON"),  # past the parser's depth (RecursionError)
                             ('{"type": ["power"], "action": "stop"}', "string type")):  # once a TypeError
                await ws.send_str(bad)
                while (m := json.loads((await ws.receive(timeout=10)).data))["type"] != "refused":
                    pass
                assert why in m["message"]  # refused; the page's connection goes on
            await ws.send_str(json.dumps({"type": "stream", "target": [0] * 6, "pad": "x" * 70_000}))
            while (m := await ws.receive(timeout=10)).type == WSMsgType.TEXT:
                pass
            assert m.type == WSMsgType.CLOSE and m.data == WSCloseCode.MESSAGE_TOO_BIG  # past MAX_MSG
    asyncio.run(go())


def test_a_stop_with_no_script_running_is_refused(live):
    live._apply({"type": "mode", "mode": "balance"})
    with pytest.raises(ValueError, match="no script"):
        live._apply({"type": "stopScript"})
    assert live.mode == "balance" and type(live.host.mode).__name__ == "Balance"


def test_an_answer_goes_to_the_page_that_asked_only():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            a = await c.ws_connect("/ws")
            ha = json.loads((await a.receive(timeout=60)).data)  # read while the session builds (seconds on a loaded box): a page not
            b = await c.ws_connect("/ws")  # reading answers no heartbeat ping, and the server drops it
            hb = json.loads((await b.receive(timeout=60)).data)
            assert ha["type"] == hb["type"] == "hello" and ha["you"] != hb["you"]
            await a.send_str(json.dumps({"type": "teleport"}))
            while (m := json.loads((await a.receive(timeout=10)).data))["type"] != "refused":
                pass
            assert m["to"] == ha["you"] and m["re"] == "teleport"
            for _ in range(20):  # b sees frames, never a's refusal
                assert json.loads((await b.receive(timeout=10)).data)["type"] == "frame"
            await a.send_str(json.dumps({"type": "mode", "mode": "move"}))  # taken (the teleport, refused, took nothing)
            while json.loads((await a.receive(timeout=10)).data)["type"] != "refused":  # the machine is off: handled
                pass
            await b.send_str(json.dumps({"type": "mode", "mode": "move"}))  # a drives (its last command): b may not
            while (m := json.loads((await b.receive(timeout=10)).data))["type"] != "refused":
                pass
            assert m["re"] == "mode" and f"#{ha['you']}" in m["message"] and "has control" in m["message"]
            await a.close()
            await b.close()
    asyncio.run(go())


def test_a_new_ball_whose_mode_fails_keeps_the_old_machine(live, monkeypatch):
    live._apply({"type": "mode", "mode": "balance"})
    kept = ("plant", "ball", "host", "runner", "sensor", "lag", "safety", "spec", "mode", "landed", "throw")
    was, drawn, mode = {k: getattr(live, k) for k in kept}, live.rng.bit_generator.state, live.host.mode

    def broken(*a, **k):
        raise RuntimeError("no balancer")
    monkeypatch.setattr("host.automodes.Balancer", broken)
    with pytest.raises(RuntimeError):
        live._apply({"type": "sim", "action": "kind", "kind": "pingpong" if live.ball == "golf" else "golf"})
    assert all(getattr(live, k) is v for k, v in was.items()), [k for k, v in was.items() if getattr(live, k) is not v]
    assert live.host.mode is mode and live.rng.bit_generator.state == drawn  # the random stream as if never drawn (A17)
