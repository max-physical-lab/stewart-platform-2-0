"""The live session's build told step by step (host/progress.py, host/warming.py): a page that asks
(/ws?progress=1) hears where the build is before its hello, in order; one that does not, hello first."""

import asyncio
import json
import threading

import pytest
from aiohttp.test_utils import TestClient, TestServer

from host import progress, warming
from host.server import make_app


class Heard(list):
    """A teller that keeps what it hears: ("plan", steps), ("step", name)."""

    def plan(self, steps):
        self.append(("plan", steps))

    def step(self, name):
        self.append(("step", name))


def test_steps_are_told_only_on_the_thread_that_listens():
    heard = Heard()
    with progress.told(heard):
        progress.step("plant")
        t = threading.Thread(target=lambda: progress.step("motion space"))  # a session rebuilding itself
        t.start()
        t.join()
        progress.step("motion space")
    progress.step("plant")  # nobody listens
    assert heard == [("step", "plant"), ("step", "motion space")]
    with pytest.raises(ValueError):
        progress.step("reticulating splines")
    with pytest.raises(ValueError):
        progress.plan(("plant", "reticulating splines"))


def test_each_path_plans_the_steps_it_takes_and_a_torn_snapshot_starts_cold_anew(monkeypatch, tmp_path):
    class Fake:  # host/live.py Live: its _build's steps (a powered one does not fall)
        def __init__(self, rig, emit, powered=False, **kw):
            for name in progress.BUILD:
                if powered and name == "falling onto the stops":
                    continue
                progress.step(name)
            self.gate = type("G", (), {"paused": False})()
            self.plant = type("P", (), {"t": 0.0})()

        def stop(self):
            pass

    def path(head, restore=lambda live, keep: None, keep=tmp_path):
        monkeypatch.setattr(warming.snapshot, "head", lambda keep: head)
        monkeypatch.setattr(warming.snapshot, "restore", restore)
        heard = Heard()
        with progress.told(heard):
            warming.build(keep, None)
        return heard

    monkeypatch.setattr(warming, "Live", Fake)
    monkeypatch.setattr(warming.report, "warm", lambda rig: None)
    monkeypatch.setattr(warming.snapshot, "discard", lambda keep: None)
    built = [("step", n) for n in progress.BUILD]
    cold = path(None)
    assert cold == [("plan", (progress.CHECK, *progress.BUILD)), ("step", progress.CHECK), *built]
    assert path(None, keep=None) == [("plan", progress.BUILD), *built]  # nothing kept: nothing to check
    kept = {"ball": "golf", "on": True, "saved": 0}
    restored = path(kept)
    assert restored[2] == ("plan", (*progress.BUILD, progress.RESTORE)) and restored[-1] == ("step", progress.RESTORE)
    assert ("step", "falling onto the stops") not in restored  # powered: skipped, the next step says where

    def torn(live, keep):
        raise ValueError("torn")
    again = path(kept, torn)
    assert again[-len(built) - 1:] == [("plan", progress.BUILD), *built]  # cold after it, its steps anew


def test_a_page_that_asks_hears_the_build_steps_in_order_then_hello():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            told = await c.ws_connect("/ws?progress=1")  # at once: the prewarm is building
            plain = await c.ws_connect("/ws")
            steps = []
            while (m := json.loads((await told.receive(timeout=60)).data))["type"] == "warming":
                assert m["of"] == len(progress.BUILD) and progress.BUILD[m["step"]] == m["name"] and m["t"] >= 0
                steps.append(m["step"])
            assert m["type"] == "hello" and steps and steps == sorted(set(steps))
            assert steps[-1] == len(progress.BUILD) - 1  # the motion space: the last of a cold build (nothing kept)
            assert json.loads((await plain.receive(timeout=60)).data)["type"] == "hello"
            await told.close()
            await plain.close()
            again = await c.ws_connect("/ws?progress=1")  # built: nothing to wait for
            assert json.loads((await again.receive(timeout=10)).data)["type"] == "hello"
            await again.close()
    asyncio.run(go())
