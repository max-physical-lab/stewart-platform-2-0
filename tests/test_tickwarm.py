"""The tick and link threads load no numba kernel during a balance trial: what they call is loaded when the hub is built (host/served/tickwarm.py).
A kernel loaded on the tick is compiled there on a cold cache, seconds in which the G474 hears nothing and faults. `Dispatcher.compile` is where a
kernel's first call with new argument types goes, from the disk cache or through the compiler, so this holds on a warm cache too."""

import json
import threading

import pytest
from numba.core.dispatcher import Dispatcher

from tests import built
from tests.realws import emu_server, enable_on, next_msg, run, until


@pytest.fixture(autouse=True)
def _fresh_ball_lag():
    built.ball_lag_path()  # Balance is refused without it


def test_a_balance_trial_loads_no_kernel_on_the_tick_or_link_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    late = []
    compile_ = Dispatcher.compile

    def noted(self, sig):
        if (thread := threading.current_thread().name) in ("host-tick", "real-link"):
            late.append(f"{thread}: {self.py_func.__module__}.{self.py_func.__qualname__}{sig}")
        return compile_(self, sig)

    monkeypatch.setattr(Dispatcher, "compile", noted)

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            a = await c.ws_connect("/ws")
            me = (await next_msg(a, "hello"))["you"]
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(a, live, 60)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            await a.send_str(json.dumps({"type": "sim", "action": "drop", "xy": [20, -10], "height": 0, "v": [0, 0]}))  # a ball, or no frame is looked at
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            t = await next_msg(a, "trial", timeout=120)
            assert t["ended"] == "done", t
            await a.close()

    run(go(), 400)
    assert not late, late
