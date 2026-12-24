"""#1868: a command that waited its turn runs only for the client that sent it, under the lease it was sent under (host/session/leasing.py
run_refusal, asked by host/served/realcmd.py run). A Stop and a Release run whoever leads."""

import contextlib
import json
import threading
from types import SimpleNamespace

import pytest
from hwc.serve.lease import LEASE, Lease

from host.contract.verbs import policy_for
from host.served import realcmd
from host.session import holding, leasing
from tests.livestub import real_live, session_stub
from tests.manualclock import ManualClock
from tests.realws import SlowEnable, claimed_ws, emu_server, frame_where, next_msg, run, until

LONG = {"type": "fw", "action": "log"}
ENABLE = {"type": "power", "action": "enable"}
RELEASE = {"type": "power", "action": "release"}
STOP = {"type": "power", "action": "stop"}
CLAIM = {"type": "claim"}
RECORD = {"type": "rec", "action": "start", "name": "x"}  # free: any page records
A, B = 7, 9


# ---- the rule, on the real admission, queue and lease; the handlers record ----
class Hub:
    """hwc's hub (hwc.serve.app `socket`, `leave`) over a RealLive whose command thread is the test (`turn`)."""

    def __init__(self, monkeypatch):
        self.said: list[dict] = []
        self.ran: list[tuple] = []
        self.logged: list[tuple[str, dict]] = []
        log = SimpleNamespace(add=lambda kind, **fields: self.logged.append((kind, fields)))
        self.lease = Lease(policy_for("real"), clock=ManualClock(100.0))
        self.live = real_live(session_stub(log=log), self.said.append, lease=self.lease)
        monkeypatch.setattr(
            realcmd.verbs, "handler_for", lambda table, msg: lambda live, page, m: self.ran.append((page, dict(m)))
        )

    def send(self, page: int, msg: dict) -> None:
        assert self.lease.refuses(page, msg) is None
        if self.live.command(msg, page):
            self.lease.take(page, msg)

    def take_over(self, page: int) -> None:
        self.lease.clock.t += LEASE + 0.1  # the holder has been silent past the lease: another page's claim takes it
        self.send(page, dict(CLAIM))
        assert self.lease.holder == page

    def turn(self) -> None:
        self.live.run_queued()

    def refusals(self, page: int) -> list[str]:
        return [m["message"] for m in self.said if m.get("type") == "refused" and m["to"] == page]


@pytest.fixture
def hub(monkeypatch):
    return Hub(monkeypatch)


@pytest.mark.parametrize(
    "msg",
    [
        ENABLE,
        {"type": "power", "action": "clear"},
        {"type": "power", "action": "reboot", "leg": 2},
        {"type": "power", "action": "motor", "state": "on"},
        {"type": "mode", "mode": "idle"},
        {"type": "fan", "action": "set", "level": 0.5},
    ],
    ids=lambda m: " ".join(str(v) for v in m.values()),
)
def test_a_command_whose_page_left_is_refused_and_recorded_and_runs_for_a_page_that_stayed(hub, msg):
    hub.send(A, dict(msg))
    hub.turn()
    assert hub.ran == [(A, msg)] and hub.logged == [], hub.said  # (as it was sent: nothing of the lease is left in it)

    hub.send(A, dict(msg))
    hub.lease.leave(A)
    hub.turn()
    assert len(hub.ran) == 1, f"it ran with its page gone: {hub.ran[1:]}"
    [why] = hub.refusals(A)
    assert "page #7 no longer leads" in why and "left" in why
    [(kind, record)] = hub.logged
    assert kind == "command_not_run" and record["page"] == A and why in record["why"]
    assert (record["re"], record["action"]) == (msg["type"], msg.get("action"))


def test_a_page_that_left_is_not_covered_by_the_one_that_took_the_free_lease(hub):
    hub.send(A, dict(ENABLE))
    hub.lease.leave(A)
    hub.send(B, {"type": "mode", "mode": "idle"})  # nobody held it: B's first command takes it
    hub.turn()
    assert hub.ran == [(B, {"type": "mode", "mode": "idle"})]
    assert "left" in hub.refusals(A)[0] and hub.refusals(B) == []


def test_a_command_is_not_run_once_another_page_took_the_lease_even_if_its_page_has_it_back(hub):
    hub.send(A, dict(ENABLE))
    hub.take_over(B)
    hub.turn()
    assert hub.ran == [] and "another page took the lease" in hub.refusals(A)[0]

    hub.take_over(A)
    hub.send(A, dict(ENABLE))
    hub.take_over(B)
    hub.take_over(A)
    hub.send(A, {"type": "mode", "mode": "idle"})  # sent under the lease A has now
    hub.turn()
    assert hub.ran == [(A, {"type": "mode", "mode": "idle"})]
    assert len(hub.refusals(A)) == len(hub.logged) == 2


def test_a_command_waiting_when_somebody_takes_the_bench_is_not_run(hub, monkeypatch, tmp_path):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)
    hub.send(A, dict(ENABLE))
    holding.take(tmp_path / holding.FILE, "h1", "somebody", "a window")
    hub.turn()
    assert hub.ran == [] and "held by somebody" in hub.refusals(A)[0] and len(hub.logged) == 1


def test_a_refused_command_leaves_nothing_for_its_pages_reads_to_wait_for(hub):
    """A page's read waits behind the page's own unfinished command (host/served/realreads.py): one that will never run is finished."""
    hub.send(A, dict(ENABLE))
    assert list(hub.live.queued_by_page) == [A]
    hub.take_over(B)
    hub.turn()
    assert len(hub.refusals(A)) == 1 and hub.live.queued_by_page == {}


def test_a_renewed_claim_and_a_lease_that_only_lapsed_change_nothing(hub):
    hub.send(A, dict(ENABLE))
    hub.send(A, dict(CLAIM))
    # (silent past the lease and nobody claimed it: still A's, for a client that waits for its answer sends nothing)
    hub.lease.clock.t += LEASE + 1
    hub.turn()
    assert hub.ran == [(A, ENABLE)]


def test_the_first_command_of_a_free_lease_runs_before_the_hub_has_said_whose_the_lease_is(hub):
    """The command thread may be at the command before hwc's hub has given its page the lease (`Lease.take` comes after `command` returns)."""
    assert hub.live.command(dict(ENABLE), A) is True
    hub.turn()
    assert hub.ran == [(A, ENABLE)], hub.said


def test_a_free_command_in_the_queue_runs_for_a_page_that_never_led(hub):
    hub.send(A, dict(ENABLE))
    hub.send(B, dict(RECORD))
    hub.turn()
    assert hub.ran == [(A, ENABLE), (B, RECORD)] and hub.lease.holder == A and hub.logged == []


@pytest.mark.parametrize("gone", ["left", "taken over"])
def test_a_release_runs_whoever_leads_by_then(hub, gone):
    hub.send(A, dict(RELEASE))
    hub.lease.leave(A) if gone == "left" else hub.take_over(B)
    hub.turn()
    assert hub.ran == [(A, RELEASE)] and hub.refusals(A) == [] and hub.logged == []


# ---- the same on the emulated machine, through the server's sockets ----
class Long:
    """A running command that keeps the command thread until `end` is set (a certification may take CERTIFY_S)."""

    def __init__(self, monkeypatch):
        self.began, self.end = threading.Event(), threading.Event()
        monkeypatch.setitem(realcmd.REAL_HANDLERS, LONG["type"], self)

    def __call__(self, live, page, msg):
        self.began.set()
        assert self.end.wait(120)


@contextlib.asynccontextmanager
async def _long_command_running(monkeypatch):
    """(client, hub, live, what reached the G474, the long command, page A's socket and id): the booted machine stopped and at rest, A leads and its
    long command runs; the idle park is pinned, as after a bench hold that ran out (#953)."""
    long = Long(monkeypatch)
    async with emu_server(booted=True) as (c, hub, live):
        a, me = await claimed_ws(c, hub)
        await frame_where(a, lambda f: f["host"]["power"]["state"] == "stopped" and not f["power_can"]["enable"])
        live.idle.pin(leasing.RAN_OUT)
        power = SlowEnable(live.session.machine)
        try:
            await a.send_str(json.dumps(LONG))
            await until(long.began.is_set)
            yield c, hub, live, power, long, a, me
        finally:
            long.end.set()


async def _queue(ws, live, msg: dict) -> None:
    """`msg` sent, and waiting behind the long command."""
    before = live.inbox.qsize()
    await ws.send_str(json.dumps(msg))
    await until(lambda: live.inbox.qsize() == before + 1)


def _not_run(live) -> list[dict]:
    return live.session.log.events("command_not_run")


def test_emu_an_enable_whose_page_left_is_refused_and_recorded_and_the_machine_stays_as_it_was(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (_, hub, live, power, long, a, me):
            await _queue(a, live, ENABLE)
            await a.close()
            await until(lambda: hub.lease.holder is None)
            long.end.set()
            await until(lambda: _not_run(live) or power.calls)
            assert power.calls == [], "an Enable went to the G474 with the page that sent it gone"
            [record] = _not_run(live)
            assert (record["re"], record["action"], record["page"]) == ("power", "enable", me)
            assert f"page #{me} no longer leads" in record["why"] and "left" in record["why"]
            assert live.idle.pinned == leasing.RAN_OUT, "the Enable that never ran took the machine from the pin"
            assert live.session.status().state == "stopped"

    run(go())


def test_emu_an_enable_whose_page_stayed_runs(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (_, _, live, power, long, a, _):
            await _queue(a, live, ENABLE)
            long.end.set()
            await until(lambda: live.session.status().state == "on", 30)
            assert power.calls == ["enable"] and _not_run(live) == [] and live.idle.pinned is None
            await a.close()

    run(go())


def test_emu_an_enable_is_refused_to_its_page_once_another_client_took_over(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (c, hub, live, power, long, a, me):
            await _queue(a, live, ENABLE)
            hub.lease.last -= LEASE + 1  # A is silent past the lease
            b, _ = await claimed_ws(c, hub)
            long.end.set()
            refused = await next_msg(a, "refused", re="power")
            assert f"page #{me} no longer leads" in refused["message"] and "another page" in refused["message"]
            assert power.calls == [] and [r["page"] for r in _not_run(live)] == [me]
            await b.send_str(json.dumps(ENABLE))  # B leads: its own goes
            await until(lambda: power.calls == ["enable"])
            await a.close()
            await b.close()

    run(go())


def test_emu_a_stop_from_anyone_goes_at_once_and_a_release_goes_with_its_page_gone(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (c, hub, live, power, long, a, _):
            b = await c.ws_connect("/ws")
            await next_msg(b, "hello")
            await b.send_str(json.dumps(STOP))  # B never led
            await until(lambda: "stop" in power.answered)
            assert not long.end.is_set()  # the Stop did not wait behind the long command
            await _queue(a, live, RELEASE)
            await a.close()
            await until(lambda: hub.lease.holder is None)
            long.end.set()
            await until(lambda: "release" in power.answered)
            assert _not_run(live) == []
            await b.close()

    run(go())
