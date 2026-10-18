"""The live session kept across a server restart (host/snapshot.py): restored, it goes on bit
for bit as if it had never stopped; another build's snapshot is not used; a restarted server
comes back to the paused machine as it stood."""

import asyncio
import json

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from host import report, snapshot
from host.live import Live
from host.server import SESSION, make_app


def _on(live: Live, seconds: float) -> None:
    for _ in range(round(seconds / 0.01)):
        live.runner.advance(live.plant.t + 0.01)
        live._power()


def test_a_restored_session_goes_on_bit_for_bit(rig_json, tmp_path):
    path = tmp_path / "snap.pkl"
    a = Live(rig_json, lambda m: None, powered=True, seed=5)
    a._set_mode("stream")
    a.command({"type": "stream", "pose": [5, 0, 0, 0, 3, 0]})
    a._commands()
    a.command({"type": "sim", "action": "drop"})  # a ball in the air: contacts to come, the world's random stream
    a._commands()
    _on(a, 0.3)
    a.plant.wrench[:] = [2, 0, 0, 0, 0, 0]  # a push in flight: its step reads the plate's stale xpos
    snapshot.save(a, path)
    assert path.stat().st_mode & 0o777 == 0o600
    h = snapshot.head(path)
    assert h["ball"] == "golf" and h["on"] and not h["paused"] and h["t"] == a.plant.t

    b = Live(rig_json, lambda m: None, ball=h["ball"], powered=h["on"], seed=99)  # another machine, made this one
    snapshot.restore(b, path)
    for live in (a, b):
        live.command({"type": "stream", "pose": [-4, 2, 1, 1, 0, 2]})
        live._commands()
        _on(live, 1.0)
    fa, fb = report.frame(a), report.frame(b)
    fa.pop("w")
    fb.pop("w")
    assert np.array_equal(a.plant.d.qpos, b.plant.d.qpos) and np.array_equal(a.plant.d.qvel, b.plant.d.qvel)
    assert fa == fb  # everything a page is told
    assert a.rng.random() == b.rng.random()  # and what comes next


def test_another_builds_snapshot_boots_cold(rig_json, tmp_path, monkeypatch):
    path = tmp_path / "snap.pkl"
    snapshot.save(Live(rig_json, lambda m: None, powered=True, seed=1), path)
    assert snapshot.head(path) is not None
    monkeypatch.setattr(snapshot, "_sig", "another build")
    assert snapshot.head(path) is None
    monkeypatch.undo()
    path.chmod(0o644)
    assert snapshot.head(path) is not None
    path.chmod(0o666)  # anyone may write it: not loaded
    assert snapshot.head(path) is None
    path.chmod(0o600)
    data = path.read_bytes()
    path.write_bytes(data[:-10] + bytes(10))  # changed after the header: not unpickled
    assert snapshot.head(path) is None
    path.write_bytes(b"torn")
    assert snapshot.head(path) is None


async def _until(ws, pred, timeout=60.0) -> dict:
    """The first message for which pred holds (a deadline: a test that waits fails, it does not hang,
    and says what it saw: every message but frames, and the last frame's power and sim clock)."""
    seen, last = [], None

    async def go():
        nonlocal last
        while not pred(m := json.loads((await ws.receive()).data)):
            if m["type"] == "frame":
                last = (m["host"]["power"], m["sim"]["t"])
            else:
                seen.append(m)
        return m
    try:
        return await asyncio.wait_for(go(), timeout)
    except TimeoutError:
        raise AssertionError(f"not within {timeout} s; messages {seen}; last frame (power, t) {last}") from None


def _frame(pred):
    return lambda m: m["type"] == "frame" and pred(m)


def test_a_restarted_server_comes_back_to_the_paused_machine(tmp_path):
    keep = tmp_path / "snap.pkl"

    async def first():
        app = make_app(prewarm=True, keep=keep)
        async with TestClient(TestServer(app)) as c:
            ws = await c.ws_connect("/ws")
            assert json.loads((await ws.receive(timeout=60)).data)["type"] == "hello"
            # booted cold, and read: off once the firmware has its origins, the pose known only once the
            # host has every drive's first encoder read (USB, a random machine: Enable refused before it)
            await _until(ws, _frame(lambda m: m["host"]["power"]["state"] == "off" and m["host"]["q"] is not None))
            await ws.send_str(json.dumps({"type": "power", "action": "enable"}))
            await _until(ws, _frame(lambda m: m["host"]["power"]["state"] == "on"))
            await ws.send_str(json.dumps({"type": "sim", "action": "pause", "on": True}))
            m = await _until(ws, _frame(lambda m: m["sim"]["paused"]), 10)
            await ws.close()
            return m["sim"]["t"]

    async def second():
        app = make_app(prewarm=True, keep=keep)
        async with TestClient(TestServer(app)) as c:
            ws = await c.ws_connect("/ws")
            hello = json.loads((await ws.receive(timeout=60)).data)
            still = json.loads((await ws.receive(timeout=10)).data)
            await ws.close()
            return hello, still, app[SESSION].live

    t = asyncio.run(first())
    assert keep.exists()
    hello, still, live = asyncio.run(second())
    assert hello["power"] == "on" and hello["sim"]["paused"]  # no cold boot: on, as it was left
    assert still["sim"]["paused"] and still["sim"]["t"] == t == live.plant.t

