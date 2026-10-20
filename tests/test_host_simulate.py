"""The agent page's simulated runs (host/simulate.py): a script on the
simulated machine, sampled for playback; a wrong question is the page's (400)."""

import asyncio
from typing import Any, cast

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from host.scripts import SCRIPTS
from host.server import make_app
from host.simulate import FPS, TAIL, Simulator


@pytest.fixture(scope="module")
def sim():
    return Simulator()


def test_a_run_is_the_script_sampled_from_its_start_and_kept(sim):
    run = sim.run("heave")
    F, T = run["frames"], SCRIPTS["heave"].duration
    t = np.array([f["t"] for f in F])
    assert 0 <= t[0] < 1 / FPS and t[-1] >= T + TAIL and np.allclose(np.diff(t), 1 / FPS, atol=1 / 800)  # on the host's ticks
    pose, setpoint = (np.array([f[k] for f in F]) for k in ("pose", "setpoint"))
    assert np.abs(pose - setpoint).max() < 1  # the plant follows the host within a millimetre / degree
    assert pose[-1, 2] - pose[0, 2] == pytest.approx(20, abs=0.1)  # risen 20 mm
    assert all(len(f["q"]) == len(f["qd"]) == len(f["load"]) == 6 for f in F) and run["ratio"] > 1
    assert all(np.shape(f["joints"]) == (6, 6) for f in F)  # what the page draws, no IK there (host/report.py)
    assert sim.run("heave") is run  # the same script, the same run
    with pytest.raises(ValueError, match="scenario"):
        sim.run("dance")


def test_the_route_lists_the_scripts_and_refuses_an_unknown_one():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            assert (await (await c.get("/api/simulate")).json())["scripts"] == {n: s.label for n, s in SCRIPTS.items()}
            for body in ({"scenario": "dance"}, {}):
                r = await c.post("/api/simulate", json=body)
                assert r.status == 400 and "error" in await r.json()
    asyncio.run(go())


def test_a_run_does_not_depend_on_what_ran_before(sim):
    sim.run("heave")  # the kept session has run another script first
    fresh = Simulator().run("tilt")
    assert sim.run("tilt")["frames"] == fresh["frames"]  # every field: the drives' clocks and the USB show in q, qd


def test_the_runs_go_stale_with_the_build_products(monkeypatch):
    import space.scene  # noqa: PLC0415

    sim, made = Simulator(), []
    monkeypatch.setattr(sim, "_run", lambda name, _assets: made.append(name) or {"name": name})
    monkeypatch.setattr(space.scene, "stamp", lambda: ("a",))
    first = sim.run("hold")
    assert sim.run("hold") is first and made == ["hold"]
    sim._live = cast("Any", object())  # a session of the old assets
    monkeypatch.setattr(space.scene, "stamp", lambda: ("b",))  # npm run build meanwhile
    assert sim.run("hold") is not first and made == ["hold", "hold"] and sim._live is None
