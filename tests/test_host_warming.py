"""The live session's build told step by step (host/progress.py, host/warming.py): a page that asks
(/ws?progress=1) hears where the build is before its hello, in order; one that does not, hello first."""

import asyncio
import json
import threading

import pytest
from aiohttp.test_utils import TestClient, TestServer

from host import progress, warming
from host.server import make_app


def test_steps_are_told_only_on_the_thread_that_listens():
    heard, elsewhere = [], []
    with progress.told(heard.append):
        progress.step("plant")
        t = threading.Thread(target=lambda: progress.step("motion space"))  # a session rebuilding itself
        t.start()
        t.join()
        progress.step("motion space")
    progress.step("plant")  # nobody listens
    assert heard == ["plant", "motion space"] and not elsewhere
    with pytest.raises(ValueError):
        progress.step("reticulating splines")


def test_a_restored_build_checks_then_restores_and_a_torn_snapshot_boots_cold(monkeypatch, tmp_path):
    built = []

    class Fake:
        def __init__(self, rig, emit, **kw):
            built.append(kw)
            progress.step("plant")
            self.gate = type("G", (), {"paused": False})()
            self.plant = type("P", (), {"t": 0.0})()

        def stop(self):
            pass

    monkeypatch.setattr(warming, "Live", Fake)
    monkeypatch.setattr(warming.report, "warm", lambda rig: None)
    monkeypatch.setattr(warming.snapshot, "head", lambda keep: {"ball": "golf", "on": True, "saved": 0})
    monkeypatch.setattr(warming.snapshot, "restore", lambda live, keep: None)
    heard = []
    with progress.told(heard.append):
        warming.build(tmp_path, None)
    assert heard == ["checking the snapshot", "plant", "restoring the snapshot"]

    def torn(live, keep):
        raise ValueError("torn")
    monkeypatch.setattr(warming.snapshot, "restore", torn)
    monkeypatch.setattr(warming.snapshot, "discard", lambda keep: None)
    heard.clear()
    with progress.told(heard.append):
        warming.build(tmp_path, None)
    assert heard == ["checking the snapshot", "plant", "restoring the snapshot", "plant"]  # then cold


def test_a_page_that_asks_hears_the_build_steps_in_order_then_hello():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            told = await c.ws_connect("/ws?progress=1")  # at once: the prewarm is building
            plain = await c.ws_connect("/ws")
            steps = []
            while (m := json.loads((await told.receive(timeout=60)).data))["type"] == "warming":
                assert m["of"] == len(progress.STEPS) and progress.STEPS[m["step"]] == m["name"] and m["t"] >= 0
                steps.append(m["step"])
            assert m["type"] == "hello" and steps and steps == sorted(set(steps))
            assert progress.STEPS[steps[-1]] == "motion space"  # the last of a cold build (no snapshot here)
            assert json.loads((await plain.receive(timeout=60)).data)["type"] == "hello"
            await told.close()
            await plain.close()
            again = await c.ws_connect("/ws?progress=1")  # built: nothing to wait for
            assert json.loads((await again.receive(timeout=10)).data)["type"] == "hello"
            await again.close()
    asyncio.run(go())
