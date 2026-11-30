"""The session's recovery (host/clock.py run): a failing step, frame or commands' pass rebuilds
the machine as it was, in its mode, and tells every page (restarted); failing again within RETRY s
of simulated time after that restart stops the session (fatal) — on a cold machine too, which
starts at t ≥ LANDING (the check was against t 0, so a fault that persisted rebuilt it forever:
audit A18); one that survived RETRY may fail and restart again. A fatal error closes the pages'
sockets, so they reconnect to a new session (host/server.py). Audit A27."""

import asyncio
import json
import time
from typing import Any, cast

from aiohttp import WSCloseCode

import host.safety.certify
from host.clock import RETRY
from host.live import LANDING, Live
from host.runner import Runner
from host.server import hub


def _errors(out: list) -> list:
    return [m for m in out if m.get("type") == "error"]


def test_a_fault_that_persists_after_its_restart_stops_a_cold_session(rig_json, monkeypatch):
    live = Live(rig_json, (out := []).append, seed=0)  # cold: off, fallen onto its stops
    assert live.plant.t >= LANDING > RETRY
    steps = []

    def broken(self, t):
        steps.append(t)
        raise RuntimeError("a step failed")
    monkeypatch.setattr(Runner, "advance", broken)
    try:
        live.start()
        live.thread.join(timeout=120)
        assert not live.thread.is_alive() and live.fatal  # returned: not rebuilding forever
        errors = _errors(out)
        assert [bool(e.get("restarted")) for e in errors] == [True, False] and len(steps) == 2
        assert "restarted: a step failed" in errors[0]["message"] and "not resumed" not in errors[0]["message"]
        assert errors[1]["fatal"] and "failed twice" in errors[1]["message"]
    finally:
        live.stop()


def test_a_fault_once_and_another_after_retry_restart_it_in_its_mode(rig_json, monkeypatch):
    live = Live(rig_json, (out := []).append, powered=True, seed=0)
    live._apply({"type": "mode", "mode": "move"})
    live.k = live.max_k
    commands, advance, offsets = host.safety.certify.commands, Runner.advance, [RETRY + 0.2]
    due: list[float | None] = [None]

    def pass_fails_once(lv):  # the commands' pass itself, not one command (that is its page's)
        monkeypatch.setattr(host.safety.certify, "commands", commands)
        raise RuntimeError("the commands' pass failed")

    def flaky(self, t):  # then a step, once the restart has survived RETRY
        if due[0] is None and offsets:
            due[0] = live.plant.t + offsets.pop()
        if due[0] is not None and t >= due[0]:
            due[0] = None
            raise RuntimeError("a step failed")
        return advance(self, t)
    monkeypatch.setattr(host.safety.certify, "commands", pass_fails_once)
    monkeypatch.setattr(Runner, "advance", flaky)
    try:
        live.start()
        deadline = time.monotonic() + 120
        while len(_errors(out)) < 2 and live.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        errors = _errors(out)
        assert live.thread.is_alive() and not live.fatal
        assert [e.get("restarted") for e in errors] == [True, True]
        assert "commands' pass failed" in errors[0]["message"] and "a step failed" in errors[1]["message"]
        assert live.mode == "move"  # in its mode again, each time
    finally:
        live.stop()


def test_a_fatal_error_closes_every_page_and_a_backed_up_one_skips_frames_only():
    sent, closed = [], []

    class Page:
        closed = False

        def __init__(self, backlog):
            self.backlog = backlog

        async def send_str(self, text):
            sent.append((self, json.loads(text)["type"]))

        async def close(self, code, message):
            closed.append((self, code))

    class Transport:
        def __init__(self, n):
            self.n = n

        def get_write_buffer_size(self):
            return self.n

    async def go():
        s = hub()
        ok, slow = Page(0), Page(10**6)
        s.pages = cast("dict[Any, Any]", {ok: (1, Transport(0)), slow: (2, Transport(10**6))})  # fakes
        s._broadcast(json.dumps(f := {"type": "frame", "sim": {}}), f)
        s._broadcast(json.dumps(e := {"type": "error", "message": "x", "fatal": True}), e)
        await asyncio.sleep(0.05)
        return ok, slow
    ok, slow = asyncio.run(go())
    assert sent == [(ok, "frame"), (ok, "error"), (slow, "error")]  # the backed-up page: never the error skipped
    assert sorted(code for _, code in closed) == [WSCloseCode.INTERNAL_ERROR] * 2

