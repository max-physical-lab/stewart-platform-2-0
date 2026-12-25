"""From the `mode balance` command on, a trial loads no numba kernel and imports no module: what it calls is loaded when the hub is built
(host/served/tickwarm.py). A kernel loaded on the tick, or while a mode is installed beside it, is compiled there on a cold cache, time in which
the G474 may hear nothing and faults (#916, #945). `Dispatcher.compile` is where a kernel's first call with new argument types goes, from the disk
cache or through the compiler, so this holds on a warm cache too. The tick and link threads are watched for the whole run, before the command as
well. (A first import is seen only in a process that has not run a trial: `jobdesk test` runs a file per process.)"""

import json
import subprocess
import sys
import threading

import pytest
from numba.core.dispatcher import Dispatcher

from core.paths import ROOT
from tests import built
from tests.realws import emu_server, enable_on, next_msg, run, until


@pytest.fixture(autouse=True)
def _fresh_ball_lag():
    built.ball_lag_path()  # Balance is refused without it


A_BALLS_LIFE = """
import numpy as np
from numba.core.dispatcher import Dispatcher
from host.served.tickwarm import warm
from control.estimator import BallKF

warm()
late, compile_ = [], Dispatcher.compile
Dispatcher.compile = lambda self, sig: (late.append(self.py_func.__qualname__), compile_(self, sig))[1]
kf, still = BallKF(0.4), np.zeros(2)
for i in range(400):  # it rolls, is out of sight for 0.4 s, is seen again, lies and is hit
    kf.predict(i / 200, still)
    if not 100 <= i < 180:
        kf.correct(i / 200, np.array([min(i, 200) * 0.2 + max(i - 350, 0) * 2.0, 0.0]))
    kf.state()
kf.restart()
kf.state()
print(*late)
"""


def test_what_a_ball_can_do_loads_no_kernel_of_the_filter():
    """In a process that finds every kernel in the disk cache: there each one a tick calls is loaded by itself, where the process that compiled them has had it from the
    compile of its caller."""
    for _ in range(2):
        r = subprocess.run([sys.executable, "-c", A_BALLS_LIFE], cwd=ROOT, capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr
    assert r.stdout.split() == []


def test_a_balance_trial_loads_nothing_once_it_is_commanded(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    late, commanded, imported = [], [False], []
    compile_ = Dispatcher.compile

    def noted(self, sig):
        if (thread := threading.current_thread().name) in ("host-tick", "real-link") or commanded[0]:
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
            await a.send_str(
                json.dumps({"type": "sim", "action": "drop", "xy": [20, -10], "height": 0, "v": [0, 0]})
            )  # a ball, or no frame is looked at
            loaded, commanded[0] = set(sys.modules), True
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 10}))
            t = await next_msg(a, "trial", timeout=120)
            assert t["ended"] == "done", t
            imported.extend(sorted(set(sys.modules) - loaded))
            await a.close()

    run(go(), 400)
    assert not late, late
    assert not imported, imported
