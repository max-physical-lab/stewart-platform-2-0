"""The live session kept across a server restart (host/snapshot.py): restored, it goes on bit
for bit as if it had never stopped; another build's snapshot is not used; a restarted server
comes back to the paused machine as it stood."""

import asyncio
import json
import time

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from host import clock, report, snapshot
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
    assert h is not None and h["ball"] == "golf" and h["on"] and not h["paused"] and h["t"] == a.plant.t

    b = Live(rig_json, lambda m: None, ball=h["ball"], powered=h["on"], seed=99)  # another machine, made this one
    snapshot.restore(b, path)
    assert np.array_equal(b.safety.cursor, a.safety.cursor)  # the stream walks on from where it stood, not pose 0
    for live in (a, b):
        live.command({"type": "stream", "pose": [-4, 2, 1, 1, 0, 2]})
        live._commands()
        _on(live, 1.0)
    assert np.array_equal(a.safety.cursor, b.safety.cursor) and a.safety.limit == b.safety.limit
    fa, fb = report.frame(a), report.frame(b)
    fa.pop("w")
    fb.pop("w")
    assert np.array_equal(a.plant.d.qpos, b.plant.d.qpos) and np.array_equal(a.plant.d.qvel, b.plant.d.qvel)
    assert fa == fb  # everything a page is told
    assert a.rng.random() == b.rng.random()  # and what comes next


def test_a_session_whose_camera_has_cast_a_ray_is_kept_and_goes_on_bit_for_bit(rig_json, tmp_path):
    """balance/visual.py is a spec until the camera's first ray and a compiled model after it (neither is the plate's
    state, both pickle through Visual.__getstate__): saved before and after the first ray, restored, it goes on."""
    path = tmp_path / "snap.pkl"
    a = Live(rig_json, lambda m: None, powered=True, seed=6)
    snapshot.save(a, path)  # no ray yet
    a._set_mode("balance")
    a.command({"type": "sim", "action": "drop"})
    a._commands()
    _on(a, 0.3)
    assert a.plant.visual is not None and a.plant.visual.m is not None  # a ray was cast
    snapshot.save(a, path)
    b = Live(rig_json, lambda m: None, ball="golf", powered=True, seed=7)
    snapshot.restore(b, path)
    for live in (a, b):
        _on(live, 0.3)
    assert np.array_equal(a.plant.d.qpos, b.plant.d.qpos)


def test_another_builds_or_a_tampered_snapshot_boots_cold_and_goes(rig_json, tmp_path, monkeypatch):
    path = tmp_path / "snap.pkl"
    a = Live(rig_json, lambda m: None, powered=True, seed=1)
    snapshot.save(a, path)
    good = path.read_bytes()

    def bad(change) -> bool:  # head() refuses it, and the file is gone (a restart after does not try again)
        path.write_bytes(good)
        path.chmod(0o600)
        change()
        return snapshot.head(path) is None and not path.exists()
    assert snapshot.head(path) is not None
    assert bad(lambda: monkeypatch.setattr(snapshot, "_sig", "another build"))
    monkeypatch.undo()
    assert bad(lambda: path.chmod(0o666))  # anyone may write it: not loaded
    assert bad(lambda: path.write_bytes(good[:-10] + bytes(10)))  # changed after the header: not unpickled
    assert bad(lambda: path.write_bytes(b"torn"))
    path.write_bytes(good)
    path.chmod(0o644)
    assert snapshot.head(path) is not None


def test_kept_while_parked_only_when_it_changed_and_gone_once_it_runs_or_dies(rig_json, tmp_path):
    path = tmp_path / "snap.pkl"
    live = Live(rig_json, lambda m: None, powered=True, seed=2)
    live.keep = path
    live.gate.pause(True)
    snapshot.keep(live, path)
    written = path.stat().st_mtime_ns
    snapshot.keep(live, path)  # a page came and went: nothing changed, nothing written
    assert path.stat().st_mtime_ns == written
    live.command({"type": "power", "action": "stop"})  # a Stop while paused is taken: kept again
    live._commands()
    snapshot.keep(live, path)
    assert path.stat().st_mtime_ns != written
    snapshot.discard(path, live)  # running again: gone, and the next park writes anew
    snapshot.keep(live, path)
    assert path.exists()
    clock.fatal(live, "a test")  # died: nothing of it is kept
    assert not path.exists()


def test_a_session_that_parks_is_kept_and_resumed_is_not(rig_json, tmp_path):
    path = tmp_path / "snap.pkl"
    live = Live(rig_json, lambda m: None, powered=True, seed=4)
    live.keep = path
    live.start()
    try:
        live.command({"type": "sim", "action": "pause", "on": True})
        assert _wait(lambda: path.exists() and live.still is not None)
        live.command({"type": "sim", "action": "pause", "on": False})
        assert _wait(lambda: not path.exists())  # running again: a restart must not take it back there
    finally:
        live.stop()


def _wait(cond, timeout=30.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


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
    assert live is not None
    assert still["sim"]["paused"] and still["sim"]["t"] == t == live.plant.t



CLOSURE = """
import sys, json, host.server
from pathlib import Path
root = Path.cwd().resolve()
mods = {m.split(".")[0] for m, v in sys.modules.items()
        if getattr(v, "__file__", None) and Path(v.__file__).resolve().is_relative_to(root) and ".venv" not in v.__file__}
print(json.dumps(sorted(mods)))
"""


def test_the_signature_reads_every_package_the_server_imports_and_the_data_it_builds_from():
    """Code or data the restored session was built from but the signature does not read lets a deploy of
    another commit bring back a session with the old one's state (A15 f: Motion kept a stale chatter budget)."""
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415

    from host.delivery import OUT  # noqa: PLC0415
    from twin.materials import PATH  # noqa: PLC0415

    out = subprocess.run([sys.executable, "-c", CLOSURE], cwd=snapshot.ROOT, capture_output=True, text=True, check=True)
    packages = json.loads(out.stdout.splitlines()[-1])
    assert packages and set(packages) <= set(snapshot.SOURCES), set(packages) - set(snapshot.SOURCES)
    assert OUT.name in snapshot.ASSETS and str(PATH.relative_to(snapshot.ROOT)) in snapshot.DATA
