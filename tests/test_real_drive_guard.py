"""host/reallive.py `drive`: what a script's certification assumed (the machine on, the lease the page's, the setpoint where it started) is looked
at again when it is in, as the simulated path's guard does: a Stop or a leader that leaves while it is certified starts nothing."""

import json
import threading

import pytest

from host import realscripts
from host.scriptrun import ScriptRun
from host.host import Hold

from tests.realws import emu_server, next_msg, run, until
from tests.test_real_scripts import _enabled


def _slow(monkeypatch):
    """Excite's certification held open until `go` is set (entered: it is waiting)."""
    entered, go = threading.Event(), threading.Event()
    real = realscripts.certified

    def slow(*a, **k):
        way = real(*a, **k)
        entered.set()
        go.wait(60)
        return way
    monkeypatch.setattr(realscripts, "certified", slow)
    return entered, go


async def _until_set(e: threading.Event, secs: float):
    await until(e.is_set, secs)


def test_a_stop_while_the_script_is_certified_starts_nothing(monkeypatch):
    entered, go = _slow(monkeypatch)

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await _enabled(c, hub)
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: live.session.status().state == "on", 60)
            await a.send_str(json.dumps({"type": "script", "name": "excite", "scale": 0.25, "secs": 1.5, "taper": 0.5}))
            await _until_set(entered, 120)
            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state != "on", 30)
            go.set()
            assert "a Stop came while it was certified" in (await next_msg(a, "refused", re="script"))["message"]  # the Stop epoch (DV6), before the power check
            assert isinstance(live.session.host.mode, Hold) and live.session.mode == "hold"
            await a.close()
    try:
        run(body(), 300)
    finally:
        go.set()


def _watch_drive(live) -> list:
    """What `live.drive` raised (or None: it took the mode), one entry per call."""
    seen, real = [], live.drive

    def drive(*a, **k):
        try:
            real(*a, **k)
        except ValueError as e:
            seen.append(e)
            raise
        seen.append(None)
    live.drive = drive
    return seen


def test_a_leader_that_leaves_while_the_script_is_certified_starts_nothing(monkeypatch):
    entered, go = _slow(monkeypatch)

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await _enabled(c, hub)
            seen = _watch_drive(live)
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: live.session.status().state == "on", 60)
            await a.send_str(json.dumps({"type": "script", "name": "excite", "scale": 0.25, "secs": 1.5, "taper": 0.5}))
            await _until_set(entered, 120)
            await a.close()  # the lease is free now
            await until(lambda: hub.lease.holder is None, 10)
            go.set()
            await until(lambda: seen, 10)
            assert "lease moved" in str(seen[0])
            assert not isinstance(live.session.host.mode, ScriptRun) and live.started_by is None
            assert live.session.mode == "hold" and live.recording is None
    try:
        run(body(), 300)
    finally:
        go.set()


def test_a_certification_past_its_limit_is_cancelled_and_its_stuck_worker_restarted(monkeypatch):
    """host/realscripts.py `_ask`: the next start does not queue behind a call that never answers (host/certify.py's own rule for a way out)."""
    from host import certify
    from host.worker import CallFuture

    class Stuck:
        def __init__(self):
            self.f, self.cancelled, self.restarted = None, [], threading.Event()
            self.running = 1

        def call(self, name, *args):
            self.f = CallFuture()
            self.f.id = 1
            return self.f

        def cancel(self, f):
            self.cancelled.append(f)

        def restart(self):
            self.restarted.set()

    monkeypatch.setattr(realscripts, "CERTIFY_S", 0.05)
    monkeypatch.setattr(certify, "GRACE", 0.05)
    w = Stuck()
    with pytest.raises(ValueError, match="not certified"):
        realscripts.certified(w, "excite", {"scale": 0.25, "secs": 1.0, "taper": 0.5}, [0, 0, 0, 0, 0, 0], 800.0)
    assert w.cancelled == [w.f] and w.restarted.wait(2)


def test_a_stop_during_certification_voids_the_start_even_after_reenable(monkeypatch):
    """DV6 (04 P1.1): Stop, then Enable again, while a script is certified: the run that was certified before the Stop is not installed."""
    entered, go = _slow(monkeypatch)

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await _enabled(c, hub)
            seen = _watch_drive(live)
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: live.session.status().state == "on", 60)
            await a.send_str(json.dumps({"type": "script", "name": "excite", "scale": 0.25, "secs": 1.5, "taper": 0.5}))
            await _until_set(entered, 120)
            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state == "stopped", 30)
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))  # queued behind the certification (one command at a time)
            go.set()
            assert "a Stop came while it was certified" in (await next_msg(a, "refused", re="script"))["message"]
            await until(lambda: live.session.status().state == "on", 60)  # the Enable after it: on, and still nothing of the voided run
            assert "a Stop came" in str(seen[0]) and not isinstance(live.session.host.mode, ScriptRun)
            await a.close()
    try:
        run(body(), 300)
    finally:
        go.set()
